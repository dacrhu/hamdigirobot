"""Automatic mode detection: which mode is the signal under the marker?

Qt-free. `ModeDetector.feed()` takes raw capture audio as it arrives and
returns a `Detection` once it has decided (or given up).

1. After SPECTRUM_SECONDS the averaged spectrum picks the signal near the
   marker, and simple features tell the narrow modes apart:
   - RTTY: two tones which are on alternately, framed as Baudot characters,
   - PSK31 / BPSK63: a narrow carrier whose power pulses at the symbol rate,
   - CW: a narrow carrier that is keyed on and off,
   - WEFAX: a frequency which repeats from line to line (other_modes),
   - SITOR-B / NAVTEX: two tones 170 Hz apart on which the decoder
     synchronises (tried before RTTY, which looks the same in the spectrum).
2. While trial decoding, RTTY and SITOR-B are looked for again in the longer
   audio.
3. A wide signal may be Olivia or Contestia. These look alike in the
   spectrum, so every plausible variant is trial-decoded (MfskDecoderCore)
   until one of them clearly synchronises.

Some modes we can't decode are named (see other_modes, idling FSK, and synchronous FSK
once everything else has failed); anything else is
reported as not recognised: better no switch than a wrong one.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from hamdigirobot.decoder.efr_decoder import SHIFT_HZ as EFR_SHIFT_HZ
from hamdigirobot.decoder.efr_decoder import EfrDecoderCore
from hamdigirobot.decoder.time_decoder import find_time_code
from hamdigirobot.decoder.mfsk_decoder import MfskDecoderCore
from hamdigirobot.decoder.other_modes import (
    analytic_band,
    find_ardop,
    find_ft,
    find_sstv,
    find_wefax,
    is_stanag4285,
    is_voice,
    mode_for_dial,
)
from hamdigirobot.decoder.sitor_decoder import SHIFT_HZ as SITOR_SHIFT_HZ
from hamdigirobot.decoder.sitor_decoder import SitorDecoderCore
from hamdigirobot.decoder.wefax_decoder import DEVIATION_HZ as FAX_DEVIATION_HZ
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE as RATE
from hamdigirobot.dsp.tone_detector import StreamingDecimator
from hamdigirobot.modes.mfsk_code import BANDWIDTH_CHOICES, TONE_CHOICES
from hamdigirobot.modes.time_signals import STATIONS, station_at
from hamdigirobot.tx.mfsk_modulator import MfskParams, center_range

SPECTRUM_SECONDS = 6.0
TRIAL_STAGES_SECONDS = (8.0, 13.0, 20.0, 32.0)  # total audio at each verdict
SEARCH_HZ = 250.0  # how far from the marker the signal may be
# A wide-shift RTTY tone is further from the marker: searched if nothing closer.
WIDE_SEARCH_HZ = 450.0
# WEFAX: the marker may be on the centre, on black or on white, and a chart
# shows one of the tones only.
FAX_SEARCH_HZ = 900.0
# Centres at which both black and white get through an SSB receiver.
FAX_CENTER_HZ = (700.0, 2500.0)
FAX_USUAL_CENTER_HZ = 1900.0
WEAK_DB = 3.0  # a weak wide signal, above the floor after smoothing
MIN_PEAK_DB = 12.0  # above the noise floor, else "no signal"
# This far below the strong parts of the spectrum is not the band's noise but
# what the receiver's filter has cut off.
FILTERED_DB = 40.0
FFT_SIZE = 4096  # ~2 Hz bins
RTTY_SHIFTS = (170, 200, 425, 450, 850)
RTTY_BAUDS = (45.45, 50.0, 75.0)
# Share of the start bits followed by a whole Baudot frame. Real RTTY is near
# 1; other FSK keyed at random gets a stop bit right half of the time at best.
RTTY_MIN_FRAMED = 0.7
RTTY_MIN_FRAMES = 10
# Between transmissions there is only noise, with many edges and no frames:
# only stretches with this share of the signal's level count.
RTTY_ON_LEVEL = 0.15
# Synchronous FSK (no start / stop bits; military and utility links) is only
# named. Its tone changes all fall on one symbol clock: the share of them that
# does, in blocks short enough for the clock not to drift. Ascending: a signal
# also fits the multiples of its rate.
SYNC_BAUDS = (50.0, 75.0, 100.0, 150.0, 200.0)
SYNC_BLOCK_SECONDS = 4.0
# Of the synchronous links, 50 Bd with about 200 Hz shift is named CIS-50-50.
TONE_SMOOTH_HZ = 40.0
TONE_REFINE_HZ = 40.0  # how far the real tones may be from the first estimate
CIS_BAUD = 50.0
CIS_SHIFT_HZ = 200
CIS_SHIFT_TOLERANCE_HZ = 30
SYNC_MIN_LOCK = 0.75
SYNC_MIN_EDGES = 40  # per block
# Share of the intervals between tone changes which are a single symbol (half
# in random data). Almost none: the clock found is a multiple of the real one,
# as with two stations taking turns, half a symbol apart.
SYNC_MIN_SINGLES = 0.15
# A link with nothing to send often just alternates its two tones. Named when
# nearly all the intervals between tone changes are equal (random data: half).
REVERSAL_BAUDS = (20.0, 110.0)
REVERSAL_MIN_REGULAR = 0.85
REVERSAL_MIN_INTERVALS = 40
# Start / stop framing with any of these character lengths means it isn't.
ASYNC_DATA_BITS = (5, 6, 7, 8)
# Shifts _find_two_tones may report for SITOR's 170 Hz. The decoder has to see
# this many DX/RX pairs in synchronisation (one per 0.14 s), with this share of
# them agreeing: ARQ modes using the same code can fool it for a while.
SITOR_FOUND_SHIFTS = (170, 200)
SITOR_MIN_PAIRS = 20
SITOR_MIN_AGREEING = 0.75
# Squaring BPSK removes its modulation and leaves steady lines: BPSK scores
# above 1 on _squared_coherence, PSK with more phases stays well below.
PSK_MIN_COHERENCE = 0.9
# Morse timing: dot lengths of about 5 to 60 wpm, and the share of the marks
# (1 or 3 dots) and gaps (1, 3 or 7) which must fit one of them.
CW_DOT_SECONDS = (0.02, 0.26)
CW_MARKS_FIT = 0.8
CW_GAPS_FIT = 0.7
WIDE_HZ = 100.0  # wider than this may be MFSK
TRIAL_MIN_SCORE = 5.0  # sync signal/noise; pure noise stays below ~4
TRIAL_SURE_SCORE = 6.0  # enough to stop before the last stage
TRIAL_MARGIN = 1.15  # best / second best


@dataclass(frozen=True)
class Detection:
    mode: str | None  # modes.ModeSpec.key, None = not recognised
    message: str
    pitch_hz: int = 0  # CW pitch / RTTY mark / PSK carrier / MFSK centre
    shift_hz: int = 0  # RTTY
    tones: int = 0  # Olivia / Contestia
    bandwidth_hz: int = 0
    other: str = ""  # a recognised mode which isn't supported (mode is None)
    station: str = ""  # time signal: modes.time_signals key, "" = can't tell


class ModeDetector:
    def __init__(self, sample_rate: int, marker_hz: float, dial_hz: float | None = None) -> None:
        """`marker_hz`: the audio frequency the operator has tuned to (the
        middle of the signal). `dial_hz`: the rig's frequency, if known."""
        self.dial_hz = dial_hz
        self.sample_rate = sample_rate
        self.marker_hz = float(marker_hz)
        self._chunks: list[np.ndarray] = []
        self._samples = 0
        self._spectrum_done = False
        self._fsk: tuple[float, int] | None = None  # two tones: mark, shift
        self._trials: list[tuple[MfskParams, MfskDecoderCore]] = []
        self._trial_fed = 0  # chunks already given to the trial decoders
        self._stage = 0
        #: Set (from any thread) to abandon a detection in progress.
        self.cancelled = False

    @property
    def seconds(self) -> float:
        return self._samples / self.sample_rate

    def feed(self, samples: np.ndarray) -> Detection | None:
        self._chunks.append(np.array(samples, dtype=np.float32))
        self._samples += len(samples)
        if not self._spectrum_done:
            if self.seconds < SPECTRUM_SECONDS:
                return None
            self._spectrum_done = True
            return self._classify(np.concatenate(self._chunks))
        if self.seconds < TRIAL_STAGES_SECONDS[self._stage]:
            return None
        return self._find_fsk_again() or self._judge_trials()

    # -- spectrum stage ---------------------------------------------------

    def _classify(self, audio: np.ndarray) -> Detection | None:
        x = StreamingDecimator(input_rate=self.sample_rate).process(audio).astype(np.float64)
        freqs, power = _average_spectrum(x)
        band = (freqs >= 200) & (freqs <= 3500)
        floor = _noise_floor(power[band])
        # First: a telegram with a right checksum leaves no doubt.
        timesig = self._find_timesig(x, freqs, power, band, floor) or self._find_time_code(x, freqs, power, band, floor)
        if timesig is not None:
            return timesig
        # On these frequencies several stations overlap, and the rig's
        # frequency says more than any one of them.
        reserved = mode_for_dial(self.dial_hz)
        if reserved is not None and power[band].max() >= floor * 10 ** (MIN_PEAK_DB / 10):
            khz = self.dial_hz / 1000.0
            return Detection(None, f"the rig is on {khz:.1f} kHz, the usual {reserved} frequency", other=reserved)
        # (Its frame period is all that is checked, hence "probably".)
        if is_stanag4285(x):
            message = "a serial HF modem with a 106.67 ms frame, probably STANAG 4285"
            return Detection(None, message, other="probably STANAG 4285")
        sstv = find_sstv(x)
        if sstv is not None:
            return Detection(None, f"SSTV pictures, line timing like {sstv}", other="SSTV")
        # Before the narrow modes: one harmonic in syllables looks like keying.
        if is_voice(x):
            return Detection(None, "it sounds like speech", other="Voice (SSB)")
        fax = self._find_wefax(x, freqs, power, band, floor)
        if fax is not None:
            return fax
        # Before the two tone and MFSK checks: its leader and tones pass for those.
        ardop = self._find_ardop(x, freqs, power, band)
        if ardop is not None:
            return ardop
        peak = self._peak(freqs, power, band)
        if peak is None or power[peak] < floor * 10 ** (MIN_PEAK_DB / 10):
            return self._try_weak(freqs, power, floor, "no signal near the marker")

        low, high = _occupied_band(freqs, power, peak, floor)
        width = high - low
        fsk = _find_two_tones(x, freqs, power, peak, floor)
        if fsk is not None:
            self._fsk = fsk
            mark, shift = fsk
            sitor = self._find_sitor(audio, mark, shift)
            if sitor is not None:
                return sitor
            # Before RTTY: reversals can happen to fit its framing.
            idle = _find_reversals(x, mark, shift)
            if idle is not None:
                return idle
            if _has_baudot_frames(x, mark, shift):
                return _rtty_detection(mark, shift)
            # Some other FSK, so not CW or PSK; MFSK can still look like this.
            if width < shift:
                self._start_trials(mark + shift / 2.0, float(shift))
            else:
                self._start_trials((low + high) / 2.0, width)
            return None
        carrier = _refine(freqs, power, peak)

        psk = _find_psk(x, freqs, power, carrier, low, high)
        if psk is not None:
            return psk
        ft = find_ft(x, (low + high) / 2.0) if width <= 1.5 * WIDE_HZ else None
        if ft is not None:
            return Detection(None, f"{ft} at {carrier:.0f} Hz", other=ft)
        if width <= WIDE_HZ:
            # Below the noise one tone of an MFSK signal can stick out alone.
            if _is_keyed(x, carrier) and _stands_alone(freqs, power, floor, carrier) and _is_morse(x, carrier):
                return Detection("cw", f"CW at {carrier:.0f} Hz", pitch_hz=round(carrier))
            offset = np.abs(freqs - carrier)
            excess = np.clip(power - floor, 0.0, None)
            if excess[offset <= 6].sum() >= 0.9 * excess[offset <= 60].sum():
                name = "Unmodulated carrier"
                return Detection(None, f"a steady carrier at {carrier:.0f} Hz", other=name)
            return self._try_weak(freqs, power, floor, f"narrow signal at {carrier:.0f} Hz, but not CW or PSK")

        self._start_trials((low + high) / 2.0, width)
        return None

    def _peak(self, freqs: np.ndarray, power: np.ndarray, band: np.ndarray) -> int | None:
        """The bin of the signal the operator means."""
        peak = self._strongest(freqs, power, band, WIDE_SEARCH_HZ)
        near = self._strongest(freqs, power, band, SEARCH_HZ)
        # A closer signal wins, unless it is only the skirt of the other one.
        if near is not None and power[near] >= power[peak] / 16:
            return near
        return peak

    def _find_timesig(
        self, x: np.ndarray, freqs: np.ndarray, power: np.ndarray, band: np.ndarray, floor: float
    ) -> Detection | None:
        """An EFR time signal: the strongest tone near the marker is one of its
        two, and a telegram with a right checksum comes through."""
        peak = self._strongest(freqs, power, band, WIDE_SEARCH_HZ)
        if peak is None or power[peak] < floor * 10 ** (MIN_PEAK_DB / 10):
            return None
        tone = _refine(freqs, power, peak)
        for center in (tone + EFR_SHIFT_HZ / 2.0, tone - EFR_SHIFT_HZ / 2.0):
            if center < EFR_SHIFT_HZ:
                continue
            core = EfrDecoderCore(RATE, center)
            core.process_block(x)
            if not core.telegrams:
                continue
            station = None if self.dial_hz is None else station_at(self.dial_hz, center)
            name = f", {station.name}" if station else ""
            return Detection(
                "timesig",
                f"time signal (long wave ripple control{name}) at {center:.0f} Hz",
                pitch_hz=round(center),
                station=station.key if station else "",
            )
        return None

    def _find_time_code(
        self, x: np.ndarray, freqs: np.ndarray, power: np.ndarray, band: np.ndarray, floor: float
    ) -> Detection | None:
        """A time station which keys its carrier once a second."""
        peak = self._peak(freqs, power, band)
        if peak is None or power[peak] < floor * 10 ** (MIN_PEAK_DB / 10):
            return None
        tone = _refine(freqs, power, peak)
        code = find_time_code(x, tone)
        if code is None:
            return None
        station = None
        if self.dial_hz is not None:
            station = station_at(self.dial_hz, tone, code) or station_at(self.dial_hz, tone)
        if station is None:
            station = next(s for s in STATIONS if s.code == code)
            name = f"keyed like {station.name}; check the Station"
        else:
            name = station.name
        return Detection("timesig", f"time signal ({name}) at {tone:.0f} Hz", pitch_hz=round(tone), station=station.key)

    def _find_wefax(
        self, x: np.ndarray, freqs: np.ndarray, power: np.ndarray, band: np.ndarray, floor: float
    ) -> Detection | None:
        peak = self._strongest(freqs, power, band, FAX_SEARCH_HZ)
        if peak is None or power[peak] < floor * 10 ** (MIN_PEAK_DB / 10):
            return None
        found = find_wefax(x, float(freqs[peak]))
        if found is None:
            return None
        tone, white = found
        center = tone - FAX_DEVIATION_HZ if white else tone + FAX_DEVIATION_HZ
        if FAX_CENTER_HZ[0] <= center <= FAX_CENTER_HZ[1]:
            return Detection("wefax", f"WEFAX chart around {center:.0f} Hz", pitch_hz=round(center))
        # On USB a lower dial frequency raises the audio.
        way = "lower" if center < FAX_USUAL_CENTER_HZ else "higher"
        khz = abs(FAX_USUAL_CENTER_HZ - center) / 1000.0
        message = f"a weather chart, but part of it is outside the passband: tune {khz:.1f} kHz {way} (on USB)"
        return Detection(None, message, other="WEFAX, mistuned")

    def _find_ardop(self, x: np.ndarray, freqs: np.ndarray, power: np.ndarray, band: np.ndarray) -> Detection | None:
        # No level check: short bursts hardly show in the averaged spectrum.
        peak = self._strongest(freqs, power, band, SEARCH_HZ)
        if peak is None:
            return None
        middle = find_ardop(x, float(freqs[peak]))
        if middle is None:
            return None
        return Detection(None, f"ARDOP data bursts around {middle:.0f} Hz", other="ARDOP")

    def _find_sitor(self, audio: np.ndarray, mark: float, shift: int) -> Detection | None:
        if shift not in SITOR_FOUND_SHIFTS:
            return None
        center = mark + SITOR_SHIFT_HZ / 2.0
        core = SitorDecoderCore(self.sample_rate, center)
        core.process_block(audio)
        if core.pairs < SITOR_MIN_PAIRS or core.agreeing_pairs < SITOR_MIN_AGREEING * core.pairs:
            return None
        return Detection("sitorb", f"SITOR-B / NAVTEX at {center:.0f} Hz", pitch_hz=round(center))

    def _find_fsk_again(self) -> Detection | None:
        """RTTY often needs longer than the first look: an over ends, or fades
        or another station get in the way. Try all the audio and its end."""
        audio = np.concatenate(self._chunks)
        for part in (audio, audio[-int(SPECTRUM_SECONDS * self.sample_rate) :]):
            x = StreamingDecimator(input_rate=self.sample_rate).process(part).astype(np.float64)
            freqs, power = _average_spectrum(x)
            band = (freqs >= 200) & (freqs <= 3500)
            floor = _noise_floor(power[band])
            timesig = self._find_timesig(x, freqs, power, band, floor)
            if timesig is not None:
                return timesig
            fax = self._find_wefax(x, freqs, power, band, floor)
            if fax is not None:
                return fax
            ardop = self._find_ardop(x, freqs, power, band)
            if ardop is not None:
                return ardop
            peak = self._peak(freqs, power, band)
            if peak is None or power[peak] < floor * 10 ** (MIN_PEAK_DB / 10):
                continue
            fsk = _find_two_tones(x, freqs, power, peak, floor)
            if fsk is None:
                continue
            sitor = self._find_sitor(part, *fsk)
            if sitor is not None:
                return sitor
            # Before RTTY: reversals can happen to fit its framing.
            idle = _find_reversals(x, *fsk)
            if idle is not None:
                return idle
            if _has_baudot_frames(x, *fsk):
                return _rtty_detection(*fsk)
            self._fsk = fsk
        return None

    def _find_sync_fsk(self) -> Detection | None:
        if self._fsk is None:
            return None
        audio = np.concatenate(self._chunks)
        x = StreamingDecimator(input_rate=self.sample_rate).process(audio).astype(np.float64)
        baud = None
        # The tones found in the first look can be some Hz off (and the shift
        # snapped to a usual one), which the symbol clock search can't take.
        for mark, shift in (_refined_tones(x, *self._fsk), self._fsk):
            baud = _sync_baud(x, mark, shift)
            if baud is not None:
                break
        if baud is None:
            return None
        name = f"Synchronous FSK, {baud:g} Bd"
        message = f"synchronous FSK data, {baud:g} baud, shift {shift} Hz (not RTTY)"
        if baud == CIS_BAUD and abs(shift - CIS_SHIFT_HZ) <= CIS_SHIFT_TOLERANCE_HZ:
            # (Only the public speed and shift are checked, hence "probably".)
            name += ", probably CIS-50-50"
            message += ", probably CIS-50-50 (judged by speed and shift alone)"
        return Detection(None, message, other=name)

    def _strongest(self, freqs: np.ndarray, power: np.ndarray, band: np.ndarray, search_hz: float) -> int | None:
        found = np.flatnonzero(band & (np.abs(freqs - self.marker_hz) <= search_hz))
        return int(found[power[found].argmax()]) if len(found) else None

    def _try_weak(self, freqs: np.ndarray, power: np.ndarray, floor: float, otherwise: str) -> Detection | None:
        """Olivia and Contestia decode well below the noise, where no single
        bin stands out: look for a wide hump instead and trial-decode that."""
        size = int(round(60.0 / (freqs[1] - freqs[0])))
        smooth = np.convolve(power, np.ones(size) / size, mode="same")
        near = np.flatnonzero(np.abs(freqs - self.marker_hz) <= SEARCH_HZ)
        if len(near):
            peak = int(near[smooth[near].argmax()])
            threshold = floor * 10 ** (WEAK_DB / 10)
            if smooth[peak] >= threshold:
                threshold = max(threshold, floor + (smooth[peak] - floor) / 4)
                low, high = _occupied_band(freqs, smooth, peak, threshold / 10**0.8)
                # (Wider than any variant: just the receiver's noise passband.)
                if WIDE_HZ < high - low < 1.05 * BANDWIDTH_CHOICES[-1]:
                    self._start_trials((low + high) / 2.0, high - low)
                    return None
        return Detection(None, otherwise)

    # -- Olivia / Contestia trial decoding ---------------------------------

    def _start_trials(self, center_hz: float, width_hz: float) -> None:
        bandwidths = sorted(BANDWIDTH_CHOICES, key=lambda b: abs(np.log(b / width_hz)))[:2]
        self._width_hz = width_hz
        for bandwidth in bandwidths:
            low, high = center_range(bandwidth)
            center = float(min(max(round(center_hz), low), high))
            for tones in TONE_CHOICES:
                for contestia in (False, True):
                    params = MfskParams(center, tones, bandwidth, contestia)
                    core = MfskDecoderCore(self.sample_rate, params, fast=True)
                    self._trials.append((params, core))

    def _judge_trials(self) -> Detection | None:
        new = np.concatenate(self._chunks[self._trial_fed :])
        self._trial_fed = len(self._chunks)
        step = self.sample_rate // 4
        for _params, core in self._trials:
            for start in range(0, len(new), step):
                if self.cancelled:
                    return None
                core.process_block(new[start : start + step])
        ranked = sorted(self._trials, key=lambda t: t[1].best_sync_snr, reverse=True)
        best, second = ranked[0][1].best_sync_snr, ranked[1][1].best_sync_snr
        last = self._stage == len(TRIAL_STAGES_SECONDS) - 1
        self._stage += 1
        needed = TRIAL_MIN_SCORE if last else TRIAL_SURE_SCORE
        if best >= needed and best >= TRIAL_MARGIN * second:
            params = ranked[0][0]
            key = "contestia" if params.contestia else "olivia"
            name = "Contestia" if params.contestia else "Olivia"
            return Detection(
                key,
                f"{name} {params.tones}/{params.bandwidth_hz} at {params.center_hz:.0f} Hz",
                pitch_hz=round(params.center_hz),
                tones=params.tones,
                bandwidth_hz=params.bandwidth_hz,
            )
        if last:
            sync = self._find_sync_fsk()
            if sync is not None:
                return sync
            return Detection(None, f"signal about {self._width_hz:.0f} Hz wide, but not decodable as Olivia or Contestia")
        return None


def _noise_floor(power: np.ndarray) -> float:
    """The level of the noise within the receiver's passband."""
    passed = power[power > np.percentile(power, 90) * 10 ** (-FILTERED_DB / 10)]
    return max(float(np.percentile(passed, 25)) if len(passed) else 0.0, 1e-20)


def _rtty_detection(mark: float, shift: int) -> Detection:
    message = f"RTTY, mark {mark:.0f} Hz, shift {shift} Hz"
    return Detection("rtty", message, pitch_hz=round(mark), shift_hz=shift)


def _find_reversals(x: np.ndarray, mark: float, shift: int) -> Detection | None:
    """Two tones strictly taking turns: an FSK link idling, no data."""
    d, on = _tone_balance(x, mark, shift, int(RATE / REVERSAL_BAUDS[1]))
    # With hysteresis: noise around an edge must not count as more edges.
    state = np.where(d > 0.3, 1, np.where(d < -0.3, -1, 0)) * on
    at = np.flatnonzero(state)
    edges = at[1:][np.diff(state[at]) != 0]
    intervals = np.diff(edges) / RATE
    if len(intervals) < REVERSAL_MIN_INTERVALS:
        return None
    typical = np.median(intervals)
    regular = intervals[np.abs(intervals - typical) < 0.2 * typical]
    if len(regular) < REVERSAL_MIN_REGULAR * len(intervals):
        return None
    baud = 1.0 / regular.mean()
    if not REVERSAL_BAUDS[0] <= baud <= REVERSAL_BAUDS[1]:
        return None
    message = f"FSK idling (the tones only alternate, no data), {baud:.3g} baud, shift {shift} Hz"
    return Detection(None, message, other=f"Idling FSK, {baud:.3g} Bd")


def _average_spectrum(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    window = np.hanning(FFT_SIZE)
    hop = FFT_SIZE // 4
    total = np.zeros(FFT_SIZE // 2 + 1)
    count = 0
    for start in range(0, len(x) - FFT_SIZE + 1, hop):
        total += np.abs(np.fft.rfft(x[start : start + FFT_SIZE] * window)) ** 2
        count += 1
    return np.fft.rfftfreq(FFT_SIZE, 1.0 / RATE), total / max(count, 1)


def _refine(freqs: np.ndarray, power: np.ndarray, peak: int) -> float:
    """Power-weighted centre of the peak (a modulated carrier has side lines)."""
    bin_hz = freqs[1] - freqs[0]
    half = int(round(40.0 / bin_hz))
    part = slice(max(peak - half, 0), peak + half + 1)
    weights = np.where(power[part] >= power[peak] / 4, power[part], 0.0)
    return float(np.dot(freqs[part], weights) / weights.sum())


def _occupied_band(
    freqs: np.ndarray, power: np.ndarray, peak: int, floor: float, gap_hz: float = 70.0
) -> tuple[float, float]:
    """The band around `peak` that the signal fills, bridging small holes."""
    threshold = max(floor * 10 ** 0.8, power[peak] / 10 ** 1.8)
    gap = int(round(gap_hz / (freqs[1] - freqs[0])))
    occupied = np.flatnonzero(power >= threshold)
    at = int(np.searchsorted(occupied, peak))
    low = high = at
    while low > 0 and occupied[low] - occupied[low - 1] <= gap:
        low -= 1
    while high < len(occupied) - 1 and occupied[high + 1] - occupied[high] <= gap:
        high += 1
    return float(freqs[occupied[low]]), float(freqs[occupied[high]])


def _find_two_tones(
    x: np.ndarray, freqs: np.ndarray, power: np.ndarray, peak: int, floor: float
) -> tuple[float, int] | None:
    """(lower tone, shift) when two tones near `peak` are on alternately."""
    bin_hz = freqs[1] - freqs[0]
    first = _refine(freqs, power, peak)
    best: tuple[float, float, int] | None = None  # (partner's power, mark, shift)
    first_env = np.abs(analytic_band(x, first, 40.0))
    for shift in RTTY_SHIFTS:
        for direction in (-1, 1):
            target = first + direction * shift
            window = np.flatnonzero(np.abs(freqs - target) <= max(12.0, 2 * bin_hz))
            if len(window) == 0:
                continue
            other = int(window[power[window].argmax()])
            if power[other] < max(floor * 10, power[peak] / 16):
                continue
            second = _refine(freqs, power, other)
            env = np.abs(analytic_band(x, second, 40.0))
            # Only while something is being sent: silence would correlate.
            total = first_env + env
            active = total > 0.5 * np.percentile(total, 90)
            if active.mean() < 0.15:
                continue
            correlation = float(np.corrcoef(first_env[active], env[active])[0, 1])
            mark = min(first, second)
            if not _only_two_tones(freqs, power, floor, mark, shift):
                continue
            if correlation < -0.6 and (best is None or power[other] > best[0]):
                best = (float(power[other]), mark, shift)
    if best is None:
        return None
    _, mark, shift = best
    return mark, shift


def _has_baudot_frames(x: np.ndarray, mark: float, shift: int) -> bool:
    """Two alternating tones are only RTTY if they carry its characters: start
    bit (space), 5 data bits, stop bit (mark), at one of the amateur speeds.
    SITOR, ARQ, PACTOR and other FSK don't."""
    for baud in RTTY_BAUDS:
        bit = int(round(RATE / baud))
        d, on = _tone_balance(x, mark, shift, bit)
        for level in (d, -d):  # the sideband may be reversed
            good, bad = _count_frames(level, on, bit)
            if good >= RTTY_MIN_FRAMES and good >= RTTY_MIN_FRAMED * (good + bad):
                return True
    return False


def _tone_balance(x: np.ndarray, mark: float, shift: int, bit: int) -> tuple[np.ndarray, np.ndarray]:
    """Which tone is on in each one-bit window (+1 mark, -1 space), and
    whether there is a signal at all."""
    t = np.arange(len(x)) / RATE
    energy = []
    for tone in (mark, mark + shift):
        total = np.concatenate([[0], np.cumsum(x * np.exp(-2j * np.pi * tone * t))])
        energy.append(np.abs(total[bit:] - total[:-bit]) ** 2)
    d = (energy[0] - energy[1]) / (energy[0] + energy[1] + 1e-20)
    strength = np.maximum(energy[0], energy[1])
    return d, strength > RTTY_ON_LEVEL * np.percentile(strength, 90)


def _refined_tones(x: np.ndarray, mark: float, shift: int) -> tuple[float, int]:
    """The two tones' own peaks in the average spectrum, near the given ones."""
    freqs, power = _average_spectrum(x)
    # Keyed tones are as wide as the symbol rate: find the hump first, then the
    # line on top of it.
    size = max(int(round(TONE_SMOOTH_HZ / (freqs[1] - freqs[0]))), 1)
    smooth = np.convolve(power, np.ones(size) / size, mode="same")

    def peak(near: float) -> float:
        found = np.flatnonzero(np.abs(freqs - near) <= TONE_REFINE_HZ)
        hump = freqs[found[smooth[found].argmax()]]
        found = np.flatnonzero(np.abs(freqs - hump) <= TONE_SMOOTH_HZ / 2)
        return float(freqs[found[power[found].argmax()]])

    low, high = peak(mark), peak(mark + shift)
    if abs((high - low) - shift) > TONE_REFINE_HZ:
        return mark, shift
    return low, int(round(high - low))


def _sync_baud(x: np.ndarray, mark: float, shift: int) -> float | None:
    """The symbol rate, when the two tones carry synchronous data."""
    size = int(SYNC_BLOCK_SECONDS * RATE)
    for baud in SYNC_BAUDS:
        bit = int(round(RATE / baud))
        d, on = _tone_balance(x, mark, shift, bit)
        edges = np.flatnonzero((np.diff(d >= 0.0)) & on[:-1])
        # The transmitter's clock and ours differ a little.
        rates = baud * np.linspace(0.997, 1.003, 61)
        locks = []
        for start in range(0, len(d) - size + 1, size):
            block = edges[(edges >= start) & (edges < start + size)]
            if len(block) >= SYNC_MIN_EDGES:
                locks.append(np.abs(np.exp(2j * np.pi * np.outer(rates, block) / RATE).mean(axis=1)).max())
        if not locks or np.median(locks) < SYNC_MIN_LOCK:
            continue
        intervals = np.diff(edges) / bit
        intervals = intervals[intervals > 0.6]  # not the chatter of a noisy edge
        if np.mean(intervals < 1.4) < SYNC_MIN_SINGLES:
            return None
        for data in ASYNC_DATA_BITS:
            for level in (d, -d):
                good, bad = _count_frames(level, on, bit, data, skip_reversals=True)
                if good >= RTTY_MIN_FRAMES and good >= RTTY_MIN_FRAMED * (good + bad):
                    return None
        return baud
    return None


def _count_frames(
    level: np.ndarray, on: np.ndarray, bit: int, data: int = 5, skip_reversals: bool = False
) -> tuple[int, int]:
    """(complete frames, broken ones) in `level` (+1 mark, -1 space), found
    the way a UART does it: from each mark-to-space edge."""
    edges = np.flatnonzero((level[:-1] >= 0.0) & (level[1:] < 0.0)) + 1
    good = bad = i = 0
    while i < len(edges):
        # The window is half over the start bit when the level crosses zero.
        start = edges[i] - bit / 2
        points = (start + np.arange(1, data + 3) * bit).astype(int)
        if points[-1] >= len(level):
            break
        if not on[points].all():
            i += 1
            continue
        values = level[points]
        if values[0] < 0 < values[-1] and np.abs(values).min() > 0.35:
            # An idling link's reversals fit any even framing: not evidence.
            if not (skip_reversals and (np.sign(values[1:]) != np.sign(values[:-1])).all()):
                good += 1
            i = int(np.searchsorted(edges, start + (data + 2) * bit))
        else:
            bad += 1
            i += 1
    return good, bad


def _only_two_tones(freqs: np.ndarray, power: np.ndarray, floor: float, mark: float, shift: int) -> bool:
    """An MFSK signal also has a pair of tones which are rarely on together,
    but it has others between and around them."""
    peak = power[np.abs(freqs - mark) <= 55].max()
    excess = np.clip(power - max(2.0 * floor, peak / 100), 0.0, None)
    inside = (freqs >= mark - 250) & (freqs <= mark + shift + 250)
    tones = inside & ((np.abs(freqs - mark) <= 55) | (np.abs(freqs - mark - shift) <= 55))
    return bool(excess[tones].sum() >= 0.85 * excess[inside].sum())


def _find_psk(
    x: np.ndarray, freqs: np.ndarray, power: np.ndarray, carrier: float, low: float, high: float
) -> Detection | None:
    """PSK's power dips at every phase reversal: a spectral line at the symbol
    rate in |signal|^2."""
    total = power[(freqs >= low) & (freqs <= high)].sum()
    for key, label, baud in (("psk31", "PSK31", 31.25), ("bpsk63", "BPSK63", 62.5)):
        # An MFSK signal hops too fast to stay inside such a narrow band.
        if power[np.abs(freqs - carrier) <= 1.2 * baud].sum() < 0.8 * total:
            continue
        env = np.abs(analytic_band(x, carrier, 1.3 * baud))
        # Fast CW also has energy at these rates, but it has long silences.
        if _silent_fraction(env, int(2.5 * RATE / baud)) > 0.15:
            continue
        env = env**2
        env = (env - env.mean()) * np.hanning(len(env))
        spectrum = np.abs(np.fft.rfft(env, 8 * len(env)))
        f = np.fft.rfftfreq(8 * len(env), 1.0 / RATE)
        line = spectrum[np.abs(f - baud) <= 0.001 * baud].max()
        around = np.median(spectrum[(f >= 0.6 * baud) & (f <= 1.4 * baud)])
        if line > 10.0 * around and _squared_coherence(analytic_band(x, carrier, 1.3 * baud), baud) >= PSK_MIN_COHERENCE:
            # Idle PSK is two side lines: take the middle of them.
            for _ in range(3):
                part = np.abs(freqs - carrier) <= 1.3 * baud
                weights = np.where(power[part] >= power[part].max() / 4, power[part], 0.0)
                carrier = float(np.dot(freqs[part], weights) / weights.sum())
            return Detection(key, f"{label} at {carrier:.0f} Hz", pitch_hz=round(carrier))
    return None


def _squared_coherence(z: np.ndarray, baud: float) -> float:
    """How much of the signal squared is in steady lines: one carrier, plus one
    at the symbol rate on each side (idle BPSK). Judged in short blocks so that
    a slow drift doesn't matter. About 1 = clean BPSK."""
    size = int(1.5 * RATE)
    blocks = [z[i : i + size] ** 2 for i in range(0, len(z) - size + 1, size)]
    powers = np.array([np.abs(b).mean() for b in blocks])
    near = np.abs(np.fft.fftfreq(8 * size, 1.0 / RATE)) <= 24.0  # twice the tuning error
    step = int(round(baud * 8 * size / RATE))  # the symbol rate in FFT bins
    shares = []
    for b, p in zip(blocks, powers):
        if p >= 0.2 * np.percentile(powers, 90):
            lines = np.abs(np.fft.fft(b, 8 * size))
            lines = lines + np.roll(lines, step) + np.roll(lines, -step)
            shares.append(lines[near].max() / np.abs(b).sum())
    return float(np.median(shares))


def _silent_fraction(env: np.ndarray, min_length: int) -> float:
    """Share of the time spent in quiet stretches of at least `min_length`."""
    quiet = np.concatenate([[False], env < 0.25 * np.percentile(env, 90), [False]])
    edges = np.flatnonzero(np.diff(quiet.astype(np.int8)))
    lengths = edges[1::2] - edges[::2]
    return float(lengths[lengths >= min_length].sum() / len(env))


def _stands_alone(freqs: np.ndarray, power: np.ndarray, floor: float, carrier: float) -> bool:
    excess = np.clip(power - 1.5 * floor, 0.0, None)
    offset = np.abs(freqs - carrier)
    return bool(excess[offset <= 50].sum() >= 0.6 * excess[offset <= 250].sum())


def _is_keyed(x: np.ndarray, carrier: float) -> bool:
    env = np.abs(analytic_band(x, carrier, 40.0))
    top = np.percentile(env, 95)
    on = np.where(env > 0.5 * top, 1, 0)
    # Hysteresis-free count is fine after the band filter.
    starts = int(np.count_nonzero(np.diff(on) == 1))
    off_level = np.percentile(env, 10)
    # A weak PSK signal also dips often, but never stays quiet for long.
    pauses = _silent_fraction(env, int(0.06 * RATE))
    return bool(starts >= 4 and 0.1 <= on.mean() <= 0.85 and off_level < 0.35 * top and pauses > 0.08)


def _is_morse(x: np.ndarray, carrier: float) -> bool:
    """A keyed carrier is only CW with Morse timing: one tone of an FSK signal,
    a time signal or a pulsed interferer is keyed too."""
    env = np.abs(analytic_band(x, carrier, 40.0))
    top = np.percentile(env, 95)
    # With hysteresis: +1 above, -1 below, in between the last one holds.
    state = np.where(env > 0.55 * top, 1, np.where(env < 0.4 * top, -1, 0))
    last = np.maximum.accumulate(np.where(state != 0, np.arange(len(state)), 0))
    on = state[last] > 0
    edges = np.flatnonzero(np.diff(on)) + 1
    lengths = np.diff(edges) / RATE
    marks, gaps = lengths[on[edges[:-1]]], lengths[~on[edges[:-1]]]
    marks, gaps = marks[marks > 0.015], gaps[gaps > 0.01]
    if len(marks) < 4:
        return False
    return _fits_morse(marks, gaps)


def _fits_morse(marks: np.ndarray, gaps: np.ndarray) -> bool:
    """Is there a dot length which explains both the marks and the gaps?"""

    def share(lengths: np.ndarray, units: tuple[int, ...], dot: float) -> float:
        if not len(lengths):
            return 0.0
        error = np.abs(np.log(lengths[:, None] / (dot * np.array(units)))).min(axis=1)
        return float((error < 0.33).mean())

    for dot in np.geomspace(*CW_DOT_SECONDS, 80):
        inside = gaps[gaps < 12 * dot]  # longer: the operator paused
        if share(marks, (1, 3), dot) >= CW_MARKS_FIT and share(inside, (1, 3, 7), dot) >= CW_GAPS_FIT:
            return True
    return False
