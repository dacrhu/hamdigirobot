"""Time signal stations which send one symbol a second (DCF77, ALS162, MSF,
WWVB, JJY, BPC): audio -> keying -> seconds -> decoder.timecodes -> text.
Receive only. Qt-free, with the same interface as the other decoder cores.

The carrier is heard as a tone (`center_hz`; followed within TRACK_HZ). A front
end turns it into 100 values a second: the tone's strength, or for ALS162,
which keys the phase, how well its phase follows one 100 ms swing. The second
marks are where keying begins (JJY: ends); once they line up, every second is
cut into ten slots. Only complete, checked frames are printed, so there is no
squelch: it takes one to two minutes until the first time appears.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import numpy as np

from hamdigirobot.decoder import timecodes
from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE as RATE
from hamdigirobot.dsp.tone_detector import StreamingDecimator

STEP = RATE // 100  # one value per 10 ms
WINDOW = 3 * STEP  # the tone's strength is taken over this
SECOND = 100  # values
TRACK_HZ = 60.0
TRACK_SAMPLES = 4 * RATE
LEVEL_MEMORY = 4 * SECOND  # values the keying threshold is judged from
LOCK_MARKS = 5  # second marks before the seconds are cut
LOCK_QUALITY = 0.7  # how well they line up (1: exactly)
MARKS_MEMORY = 20  # seconds
RELOCK = 8  # values: further off than drift takes the seconds
UNLOCKED_MEMORY = 14 * SECOND  # values kept: the seconds before the lock count
# ALS162: the seconds are averaged over each other. Its second mark is where a
# swing is nearly always present and nearly none just before (radians).
FOLD_SECONDS = 8  # before the lock
MARK_MIN_STEADY = 2.0  # mean / spread from second to second: noise stays below
MARK_MAX_SPREAD = 0.5  # radians; noise alone swings far more
UNLOCK_SECONDS = 30  # without second marks before they are given up
MARK_MIN = 0.5
MARK_MIN_CONTRAST = 0.3  # ... above what is just before
REFERENCE = 20  # ALS162: values either side the carrier's phase is taken from
SWING = np.array([0.2, 0.6, 1.0, 0.6, 0.2, -0.2, -0.6, -1.0, -0.6, -0.2])  # ALS162, radians
# ALS162 swings (radians): the one which starts a second may be weak, but a
# second without any is what ends a minute; the later ones must be clear.
SWING_PRESENT = 0.25
SWING_CLEAR = 0.4
CLOCK_TOLERANCE = timedelta(seconds=3)
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class TimeCode:
    symbol: Callable
    parse: Callable
    phase: bool = False  # keys the carrier's phase, not its strength
    mark_at_end: bool = False  # the second starts where keying ends (JJY)


CODES = {
    "dcf77": TimeCode(timecodes.symbol_dcf77, timecodes.parse_dcf77),
    "als162": TimeCode(timecodes.symbol_dcf77, timecodes.parse_dcf77, phase=True),
    "msf": TimeCode(timecodes.symbol_msf, timecodes.parse_msf),
    "wwvb": TimeCode(timecodes.symbol_wwvb, timecodes.parse_wwvb),
    "jjy": TimeCode(timecodes.symbol_jjy, timecodes.parse_jjy, mark_at_end=True),
    "bpc": TimeCode(timecodes.symbol_bpc, timecodes.parse_bpc),
}


class Keying:
    """Audio -> one flag per 10 ms: is the carrier keyed?"""

    def __init__(self, center_hz: float, phase: bool) -> None:
        self.center_hz = center_hz
        self.phase = phase
        self._tone = float(center_hz)
        self._history = np.zeros(TRACK_SAMPLES)
        self._since_tracking = 0
        self._mixed = np.zeros(0, dtype=np.complex128)
        self._angle = 0.0  # of the oscillator, so that retuning doesn't jump
        self._levels: deque[float] = deque(maxlen=LEVEL_MEMORY)
        self._sums = np.zeros(0, dtype=np.complex128)  # ALS162

    def feed(self, samples: np.ndarray) -> list[float]:
        n = len(samples)
        if n == 0:
            return []
        self._track(samples)
        step = 2 * np.pi * self._tone / RATE
        angle = self._angle + step * np.arange(n)
        self._angle = (self._angle + step * n) % (2 * np.pi)
        mixed = np.concatenate([self._mixed, samples * np.exp(-1j * angle)])
        count = max(0, (len(mixed) - WINDOW) // STEP + 1)
        cum = np.concatenate([[0], np.cumsum(mixed)])
        starts = STEP * np.arange(count)
        sums = cum[starts + WINDOW] - cum[starts]
        self._mixed = mixed[count * STEP :]
        return self._phase_scores(sums) if self.phase else self._reductions(np.abs(sums))

    def _track(self, samples: np.ndarray) -> None:
        n = min(len(samples), TRACK_SAMPLES)
        self._history = np.concatenate([self._history[n:], samples[-n:]])
        self._since_tracking += n
        if self._since_tracking < RATE:
            return
        self._since_tracking = 0
        spectrum = np.abs(np.fft.rfft(self._history * np.hanning(TRACK_SAMPLES), 2 * TRACK_SAMPLES))
        hz = RATE / (2 * TRACK_SAMPLES)
        low = max(1, int((self.center_hz - TRACK_HZ) / hz))
        high = min(len(spectrum) - 1, int((self.center_hz + TRACK_HZ) / hz) + 1)
        peak = low + int(spectrum[low:high].argmax())
        a, b, c = spectrum[peak - 1 : peak + 2]
        shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0.0
        self._tone = (peak + float(np.clip(shift, -0.5, 0.5))) * hz

    def _reductions(self, strengths: np.ndarray) -> list[float]:
        flags = []
        for strength in strengths.tolist():
            self._levels.append(strength)
            flags.append(strength)
        if not flags:
            return []
        low, high = np.percentile(np.array(self._levels), (5, 90))
        return [float(s < (low + high) / 2.0) for s in flags]

    def _phase_scores(self, sums: np.ndarray) -> list[float]:
        """The amplitude of the phase swing which starts at each value."""
        sums = np.concatenate([self._sums, sums])
        count = max(0, len(sums) - 2 * REFERENCE - len(SWING) + 1)
        self._sums = sums[count:]
        if not count:
            return []
        # Against the carrier averaged around each value: the swings average out
        # of it, and so does most of the noise.
        cum = np.concatenate([[0], np.cumsum(sums)])
        width = 2 * REFERENCE + 1
        reference = cum[width:] - cum[:-width]
        phases = np.angle(sums[REFERENCE : REFERENCE + len(reference)] * np.conj(reference))
        v = np.lib.stride_tricks.sliding_window_view(phases, len(SWING))[:count]
        v = v - v.mean(axis=1, keepdims=True)
        return (v @ SWING / (SWING @ SWING)).tolist()


class TimeDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        code: str,
        center_hz: float = 1500.0,
        waterfall_half_span_hz: int = 1000,
        now=None,
    ) -> None:
        """`code`: a key of CODES. `now`: returns the aware computer time the
        received one is compared with."""
        self.sample_rate = sample_rate
        self.code = code
        self._code = CODES[code]
        self.waterfall_half_span_hz = waterfall_half_span_hz
        self._now = now or (lambda: datetime.now(timezone.utc))
        # CwDecoderCore-compatible no-op knobs.
        self.squelch_ratio = 0.0
        self.detection_bin_span = 1.0
        self.auto_bandwidth = False
        self.manual_wpm: float | None = None

        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._spectrum = SpectrumAnalyzer(sample_rate=RATE)
        self._spectrum_window = np.zeros(self._spectrum.fft_size, dtype=np.float32)
        self._spectrum_accumulated = 0
        self._center_hz = float(center_hz)
        self._pending_center: float | None = None
        self.reset_decoder()

    @property
    def target_pitch_hz(self) -> float:
        return self._center_hz if self._pending_center is None else self._pending_center

    @target_pitch_hz.setter
    def target_pitch_hz(self, hz: float) -> None:
        self._pending_center = float(hz)  # applied by process_block's thread

    @property
    def effective_bandwidth_hz(self) -> float:
        return 2 * TRACK_HZ

    @property
    def current_wpm(self) -> float:
        return 0.0

    @property
    def squelch_open(self) -> bool:
        """Whether the second marks are being followed."""
        return self._next is not None

    def marks_once_a_second(self) -> bool:
        """ALS162: nothing like the second mark half a second from it (as with
        a signal which repeats twice a second)."""
        profile = self._profile
        before = np.mean([np.abs(np.roll(profile, k)) for k in range(5, 13)], axis=0)
        contrast = np.where(profile >= MARK_MIN, profile - before, 0.0)
        best = int(contrast.argmax())
        other = max(contrast[(best + SECOND // 2 + k) % SECOND] for k in range(-3, 4))
        return bool(other < 0.7 * contrast[best])

    def reset_decoder(self) -> None:
        self._keying = Keying(self._center_hz, self._code.phase)
        self._values: list[float] = []  # from _first on
        self._first = 0
        self._searched = 0  # values looked at for second marks
        self._marks: deque[int] = deque(maxlen=20 * MARKS_MEMORY)
        self._next: int | None = None  # where the next second starts
        self._locked_at = 0  # where the marks were last seen to line up
        self._profile = np.zeros(SECOND)  # ALS162: the seconds averaged
        self._square = np.zeros(SECOND)  # ... and their squares
        self._folded = 0
        self.fold_seconds = FOLD_SECONDS
        self.mark_min_steady = MARK_MIN_STEADY
        self.symbols = ""  # the latest seconds received
        self._last_time: datetime | None = None
        self._announced = False

    # -- processing -------------------------------------------------------

    def process_block(self, samples: np.ndarray) -> ProcessedBlock:
        if self._pending_center is not None:
            center, self._pending_center = self._pending_center, None
            if center != self._center_hz:
                self._center_hz = center
                self.reset_decoder()
        decimated = self._decimator.process(samples)
        text = ""
        # A second at a time, whatever the block's length.
        for start in range(0, len(decimated), RATE):
            self._values += self._keying.feed(decimated[start : start + RATE])
            self._find_marks()
            text += self._cut_seconds()
        return ProcessedBlock(
            decoded_text=text,
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=self.squelch_open,
        )

    def _fold(self) -> None:
        while self._searched + SECOND <= self._first + len(self._values):
            start = self._searched - self._first
            second = np.clip(self._values[start : start + SECOND], -1.5, 1.5)
            self._folded += 1
            weight = 1.0 / min(self._folded, MARKS_MEMORY)
            self._profile += weight * (second - self._profile)
            self._square += weight * (second**2 - self._square)
            self._searched += SECOND

    def _find_marks(self) -> None:
        if self._code.phase:
            self._fold()
            return
        v, first = self._values, self._first
        end = first + len(v) - 6
        for at in range(max(self._searched, first + 6), end):
            i = at - first
            before, after = sum(v[i - 5 : i]), sum(v[i : i + 5])
            if self._code.mark_at_end:
                found = before >= 4 and after <= 1 and v[i - 1] > 0.5 > v[i]
            else:
                found = before <= 1 and after >= 4 and v[i] > 0.5 > v[i - 1]
            if found:
                self._marks.append(at)
        self._searched = max(self._searched, end)

    def _phase_of_marks(self) -> tuple[float, float] | None:
        """(where within a second they are, how well they agree)."""
        if self._code.phase:
            return self._fold_mark()
        recent = np.array([m for m in self._marks if m > self._searched - MARKS_MEMORY * SECOND])
        if len(recent) < LOCK_MARKS:
            return None
        mean = np.mean(np.exp(2j * np.pi * recent / SECOND))
        return float(np.angle(mean) / (2 * np.pi) * SECOND), float(abs(mean))

    def _fold_mark(self) -> tuple[float, float] | None:
        if self._folded < self.fold_seconds:
            return None
        profile = self._profile
        before = np.mean([np.abs(np.roll(profile, k)) for k in range(5, 13)], axis=0)
        spread = np.sqrt(np.maximum(self._square - profile**2, 0.0))
        steady = (profile >= MARK_MIN) & (profile >= self.mark_min_steady * spread) & (spread <= MARK_MAX_SPREAD)
        contrast = np.where(steady, profile - before, 0.0)
        best = int(contrast.argmax())
        return (best, 1.0) if contrast[best] >= MARK_MIN_CONTRAST else None

    def _cut_seconds(self) -> str:
        text = ""
        found = self._phase_of_marks()
        if found is None or found[1] < LOCK_QUALITY:
            if self._next is not None and self._next - self._locked_at > UNLOCK_SECONDS * SECOND:
                self._next, self.symbols = None, ""
            if self._next is None:
                self._trim(self._searched - UNLOCKED_MEMORY)
                return ""
            phase = None
        else:
            phase = found[0]
            self._locked_at = self._searched
        if self._next is None:
            oldest = self._first
            self._next = oldest + int(round((phase - oldest) % SECOND))
            if not self._announced:
                self._announced = True
                text += "Second marks found, waiting for a complete time frame (1-2 minutes)…\n"
        while self._next + SECOND + 3 <= self._first + len(self._values):
            start = self._next - self._first
            self.symbols = (self.symbols + self._code.symbol(self._slots(start)))[-61:]
            text += self._format(self._code.parse(self.symbols))
            drift = 0 if phase is None else (phase - self._next + SECOND / 2) % SECOND - SECOND / 2
            if abs(drift) > RELOCK:  # it was the wrong place: start over there
                self._next += round(drift)
                self.symbols = ""
            else:
                self._next += int(np.clip(round(drift), -2, 2))
            self._next += SECOND
        self._trim(self._next - 2 * SECOND)
        return text

    def _slots(self, start: int) -> list[bool]:
        v = self._values
        if self._code.phase:
            # The later swings are looked for where this second's first one is.
            near = range(max(start - 2, 0), min(start + 3, len(v)))
            first = max(near, key=v.__getitem__)
            best = [v[first]] + [max(v[first + 10 * k - 1 : first + 10 * k + 2], default=0.0) for k in range(1, 10)]
            return [s > (SWING_CLEAR if k else SWING_PRESENT) for k, s in enumerate(best)]
        return [sum(v[start + 10 * k : start + 10 * k + 10]) > 5 for k in range(10)]

    def _trim(self, keep_from: int) -> None:
        drop = min(max(keep_from - self._first, 0), len(self._values))
        del self._values[:drop]
        self._first += drop

    def _format(self, time: datetime | None) -> str:
        if time is None:
            return ""
        previous, self._last_time = self._last_time, time
        if self.code == "bpc":
            # Two parity bits are little to go by: two frames have to agree.
            gap = None if previous is None else (time - previous).total_seconds()
            if gap is None or gap % 20 or not 0 < gap <= 60:
                return ""
        difference = self._now() - time
        note = ""
        if abs(difference) > CLOCK_TOLERANCE:
            note = f"  (the computer's clock differs by {difference.total_seconds():+.0f} s)"
        return f"{time:%Y-%m-%d} {_DAYS[time.weekday()]} {time:%H:%M:%S %Z}{note}\n"

    # -- spectrum (waterfall) ---------------------------------------------

    def _process_spectrum(self, decimated: np.ndarray) -> SpectrumSlice | None:
        n = len(decimated)
        if n == 0:
            return None
        window_len = len(self._spectrum_window)
        if n >= window_len:
            self._spectrum_window[:] = decimated[-window_len:]
        else:
            self._spectrum_window[: window_len - n] = self._spectrum_window[n:]
            self._spectrum_window[window_len - n :] = decimated
        self._spectrum_accumulated += n
        if self._spectrum_accumulated < int(RATE * SPECTRUM_HOP_SECONDS):
            return None
        self._spectrum_accumulated = 0
        return self._spectrum.analyze(
            self._spectrum_window,
            center_hz=self._center_hz,
            half_span_hz=self.waterfall_half_span_hz,
        )


# -- mode detection ---------------------------------------------------------

DETECT_MARKS = 5  # seconds which have to be seen
DETECT_SLACK = 4  # values a second mark may be off
# The ALS162 carrier (measured: ripple up to 0.5, in phase 0.67 and more).
CARRIER_MAX_RIPPLE = 0.5  # spread of the strength
CARRIER_MIN_LINE = 0.67  # share which stays in phase
CARRIER_MAX_SWUNG = 0.03  # share of the time further than SWUNG_RADIANS from it
SWUNG_RADIANS = 1.7


def find_time_code(x: np.ndarray, tone_hz: float) -> str | None:
    """A key of CODES when the carrier at `tone_hz` is keyed once a second,
    without exception. The lengths of the keying only roughly tell the
    stations apart: DCF77 and MSF look alike in a few seconds. `x`: 8 kHz."""
    keying = Keying(tone_hz, phase=False)
    flags: list[float] = []
    for start in range(0, len(x), RATE):
        flags += keying.feed(x[start : start + RATE])
    k = np.array(flags[20:]) > 0.5  # (the threshold has to settle)
    edges = np.flatnonzero(np.diff(k.astype(np.int8))) + 1
    begins, ends = edges[k[edges]], edges[~k[edges]]
    for marks, others, at_end in ((begins, ends, False), (ends, begins, True)):
        gaps = np.diff(marks)
        steps = np.round(gaps / SECOND)
        # Every one on the grid; one second may be missing (end of a minute).
        if len(marks) < DETECT_MARKS or not np.all((np.abs(gaps - SECOND * steps) <= DETECT_SLACK) & (steps >= 1)):
            continue
        if np.count_nonzero(steps > 1) > 1 or steps.max() > 2:
            continue
        lengths = [o - b for b in begins for o in [next((e for e in ends if e > b), None)] if o is not None]
        if not lengths or min(lengths) < 6 or max(lengths) > 86:
            continue
        if at_end:
            return "jjy"
        tenths = {int(round(length / 10)) for length in lengths}
        if max(tenths) >= 7:
            return "wwvb"
        if 4 in tenths:
            return "bpc"
        if 5 in tenths:
            return "msf" if tenths & {1, 3} else "wwvb"
        return "dcf77"
    return _find_als162(x, tone_hz)


def _find_als162(x: np.ndarray, tone_hz: float) -> str | None:
    if not _is_steady_carrier(x, tone_hz):
        return None
    core = TimeDecoderCore(RATE, "als162", tone_hz)
    # Fewer seconds to go by.
    core.fold_seconds = DETECT_MARKS
    core.process_block(x)
    return "als162" if core.squelch_open and core.marks_once_a_second() else None


def _is_steady_carrier(x: np.ndarray, tone_hz: float) -> bool:
    """A lone carrier whose strength stays put and whose phase only swings to
    and fro: what a phase keyed time station is, and data signals are not."""
    z = x * np.exp(-2j * np.pi * tone_hz * np.arange(len(x)) / RATE)
    spectrum = np.fft.fft(z)
    hz = np.fft.fftfreq(len(z), 1.0 / RATE)
    z = np.fft.ifft(np.where(np.abs(hz) <= TRACK_HZ, spectrum, 0.0))[RATE // 10 : -RATE // 10]
    strength = np.abs(z)
    # The carrier's share of it, allowing for the tone being a little off.
    bins = np.fft.fft(z, 4 * len(z))
    peak = int(np.abs(bins).argmax())
    if np.abs(bins[peak]) < CARRIER_MIN_LINE * strength.sum():
        return False
    carrier = np.exp(-2j * np.pi * peak * np.arange(len(z)) / len(bins))
    swung = np.abs(np.angle(z * carrier * np.conj(bins[peak]))) > SWUNG_RADIANS
    return bool(strength.std() <= CARRIER_MAX_RIPPLE * strength.mean() and swung.mean() <= CARRIER_MAX_SWUNG)
