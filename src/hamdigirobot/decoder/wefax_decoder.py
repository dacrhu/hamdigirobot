"""WEFAX (HF weather chart) receive pipeline: FM subcarrier -> scan lines.
Receive only. Qt-free, with the same interface as the other decoder cores, plus
the lines of the picture in `FaxBlock.image`.

Signal
------
An audio tone, black at center - 400 Hz and white at center + 400 Hz (1500 and
2300 Hz around the usual 1900). The drum turns at `lpm` lines per minute; with
IOC 576 a line has 1809 square pixels.

A transmission is: a start tone (black/white alternating at 300 Hz), phasing
lines (black with a short white pulse where the line starts), the picture and a
stop tone (450 Hz).

Lines are cut from the audio all the time, so a picture can be joined halfway;
the start and stop tones only mark where one begins and ends. Phasing lines
move the left edge into place; without them the operator does (`shift_phase`).
A sound card clock error slants the picture: `slant_ppm` corrects the line
length.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from scipy.signal import firwin, lfilter

from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE as RATE
from hamdigirobot.dsp.tone_detector import StreamingDecimator

WIDTH = 1809  # pixels per line: pi * IOC 576
DEVIATION_HZ = 400.0  # black and white, either side of the centre
LPM_CHOICES = (60, 90, 120, 240)
FILTER_HZ = 700.0  # half width of the signal kept around the centre
FILTER_TAPS = 65

START_TONE_HZ = 300.0
STOP_TONE_HZ = 450.0
TONE_WINDOW = RATE // 2  # samples
TONE_WINDOWS = 4  # in a row: 2 s of the tone's 5
TONE_SHARE = 0.5  # of the brightness variation at the tone's frequency
TONE_MIN_STD = 0.25  # black/white swings, not shades of noise

PHASING_PULSE = (0.025, 0.085)  # of the line (nominally 0.05)
PHASING_CONCENTRATION = 0.97  # the pulse is in one piece
PHASING_LINES = 6  # agreeing ones in a row
PHASING_AGREE = 0.01  # of the line
# After a start tone the inverted (black) phasing pulse counts too.
PHASING_AFTER_START_SECONDS = 45.0


@dataclass
class FaxBlock(ProcessedBlock):
    #: In order: ("line", uint8 array of WIDTH), ("start",) and ("stop",).
    image: list[tuple] | None = None


class WefaxDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        center_hz: float = 1900.0,
        lpm: int = 120,
        slant_ppm: float = 0.0,
        waterfall_half_span_hz: int = 1000,
    ) -> None:
        self.sample_rate = sample_rate
        self.waterfall_half_span_hz = waterfall_half_span_hz
        self.lpm = lpm
        self.slant_ppm = slant_ppm
        # CwDecoderCore-compatible no-op knobs.
        self.squelch_ratio = 0.0
        self.detection_bin_span = 0.0
        self.auto_bandwidth = False
        self.manual_wpm = None
        self.effective_bandwidth_hz = 2 * DEVIATION_HZ
        self.squelch_open = True

        self._center_hz = float(center_hz)
        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._taps = firwin(FILTER_TAPS, FILTER_HZ, fs=RATE)
        self._filter_state = np.zeros(FILTER_TAPS - 1, dtype=np.complex128)
        self._phase = 0.0  # of the mixing oscillator
        self._previous = 0j

        # Brightness samples (0 black .. 1 white) not yet cut into lines.
        self._levels = np.zeros(0)
        self._start = 0  # sample number of _levels[0]
        self._line_start = 0.0  # sample number where the next line begins
        self._shifts: deque[float] = deque()  # requested by another thread

        self._tone_buffer = np.zeros(0)
        self._tone_seen = 0.0
        self._tone_count = 0
        self._phasing: list[float] = []
        self._phasing_after_start_until = 0

        self._spectrum = SpectrumAnalyzer(sample_rate=RATE)
        self._spectrum_window = np.zeros(self._spectrum.fft_size, dtype=np.float32)
        self._spectrum_accumulated = 0

    @property
    def target_pitch_hz(self) -> float:
        """The centre: midway between black and white."""
        return self._center_hz

    @target_pitch_hz.setter
    def target_pitch_hz(self, hz: float) -> None:
        self._center_hz = float(hz)

    def shift_phase(self, fraction: float) -> None:
        """Move the left edge `fraction` of a line to the right. Thread-safe."""
        self._shifts.append(fraction)

    def reset_decoder(self) -> None:
        self._levels = np.zeros(0)
        self._line_start = float(self._start)
        self._phasing.clear()

    def process_block(self, samples: np.ndarray) -> FaxBlock:
        decimated = self._decimator.process(samples)
        image: list[tuple] = []
        if len(decimated):
            levels = self._demodulate(decimated)
            image += self._find_tones(levels)
            self._levels = np.concatenate([self._levels, levels])
            image += self._cut_lines()
        return FaxBlock(
            decoded_text="",
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=True,
            image=image or None,
        )

    def _demodulate(self, decimated: np.ndarray) -> np.ndarray:
        step = 2 * np.pi * self._center_hz / RATE
        phases = self._phase + step * np.arange(len(decimated))
        self._phase = float((self._phase + step * len(decimated)) % (2 * np.pi))
        z, self._filter_state = lfilter(
            self._taps, 1.0, decimated * np.exp(-1j * phases), zi=self._filter_state
        )
        before = np.concatenate([[self._previous], z[:-1]])
        self._previous = z[-1]
        hz = np.angle(z * np.conj(before)) * RATE / (2 * np.pi)
        return np.clip(hz / (2 * DEVIATION_HZ) + 0.5, 0.0, 1.0)

    # -- lines ------------------------------------------------------------

    def _cut_lines(self) -> list[tuple]:
        lines = []
        while True:
            length = RATE * 60.0 / self.lpm * (1.0 + self.slant_ppm * 1e-6)
            while self._shifts:
                self._line_start += (self._shifts.popleft() % 1.0) * length
            end = self._start + len(self._levels)
            if self._line_start + length + 1 > end:
                break
            positions = self._line_start - self._start + (np.arange(WIDTH) + 0.5) * length / WIDTH
            level = np.interp(positions, np.arange(len(self._levels)), self._levels)
            lines.append(("line", (level * 255 + 0.5).astype(np.uint8)))
            self._line_start += length
            self._follow_phasing(level)
        drop = min(max(int(self._line_start) - self._start - 1, 0), len(self._levels))
        self._levels = self._levels[drop:]
        self._start += drop
        return lines

    def _follow_phasing(self, level: np.ndarray) -> None:
        center = self._pulse_center(level > 0.5)
        if center is None and self._start < self._phasing_after_start_until:
            center = self._pulse_center(level <= 0.5)
        if center is None:
            self._phasing.clear()
            return
        if self._phasing and abs((center - self._phasing[-1] + 0.5) % 1.0 - 0.5) > PHASING_AGREE:
            self._phasing.clear()
        self._phasing.append(center)
        if len(self._phasing) < PHASING_LINES:
            return
        # The pulse belongs on the left edge (half of it on the right one).
        error = (center + 0.5) % 1.0 - 0.5
        if abs(error) > PHASING_AGREE / 2:
            self._shifts.append(error)
        self._phasing.clear()

    @staticmethod
    def _pulse_center(pulse: np.ndarray) -> float | None:
        """Where the pulse is (0..1 of the line), if it is a phasing pulse."""
        if not PHASING_PULSE[0] <= pulse.mean() <= PHASING_PULSE[1]:
            return None
        mean = np.exp(2j * np.pi * np.flatnonzero(pulse) / WIDTH).mean()
        if abs(mean) < PHASING_CONCENTRATION:
            return None
        return float(np.angle(mean) / (2 * np.pi) % 1.0)

    # -- start and stop tones ----------------------------------------------

    def _find_tones(self, levels: np.ndarray) -> list[tuple]:
        self._tone_buffer = np.concatenate([self._tone_buffer, levels])
        events = []
        while len(self._tone_buffer) >= TONE_WINDOW:
            window, self._tone_buffer = self._tone_buffer[:TONE_WINDOW], self._tone_buffer[TONE_WINDOW:]
            tone = self._tone_in(window)
            if tone != self._tone_seen:
                self._tone_seen, self._tone_count = tone, 0
            self._tone_count += 1
            if not tone or self._tone_count < TONE_WINDOWS:
                continue
            if tone == START_TONE_HZ:
                self._phasing_after_start_until = self._start + int(PHASING_AFTER_START_SECONDS * RATE)
            if self._tone_count == TONE_WINDOWS:
                events.append(("start",) if tone == START_TONE_HZ else ("stop",))
        return events

    @staticmethod
    def _tone_in(window: np.ndarray) -> float:
        if window.std() < TONE_MIN_STD:
            return 0.0
        power = np.abs(np.fft.rfft(window - window.mean())) ** 2
        freqs = np.fft.rfftfreq(len(window), 1.0 / RATE)
        for tone in (START_TONE_HZ, STOP_TONE_HZ):
            if power[np.abs(freqs - tone) <= 6.0].sum() >= TONE_SHARE * power.sum():
                return tone
        return 0.0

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
