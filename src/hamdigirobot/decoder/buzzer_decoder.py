"""UVB-76 ("The Buzzer", 4625 kHz USB) receive pipeline: a joke mode. Every
buzz it hears gets a line with the time and a joke. Receive only. Qt-free,
with the same interface as the other decoder cores.

On air
------
A buzz is a train of pulses, repeated about 109 times a second (9.17 ms; so
the sound is a comb of lines 109 Hz apart from 400 Hz to 2 kHz and more),
lasting about a second. Noise and speech don't repeat that exactly, so the
detector asks for the same period at lag P and 2P, stable over 0.3 s.
Measured on the air, not taken from a specification: the period range is wide.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE, StreamingDecimator

RATE = PROCESSING_SAMPLE_RATE
BAND_HZ = (300.0, 2600.0)
FRAME = RATE // 10  # 0.1 s
MIN_PERIOD = int(0.007 * RATE)  # samples (measured: 9.17 ms)
MAX_PERIOD = int(0.012 * RATE)
MIN_SCORE = 0.22  # normalised correlation at P and 2P, averaged
PERIOD_TOLERANCE = 1  # samples, from the buzz's first frame on (speech drifts)
HALF_PERIOD_MAX = 0.7  # of the score: the correlation at half the period
START_FRAMES = 5  # periodic frames in a row which make a buzz
HOLD_FRAMES = 3  # a buzz goes on through this many frames without one (fading)

JOKES = (
    "Still here. Still buzzing. Still nobody knows why.",
    "Somebody has to keep the 4625 kHz warm.",
    "That's not a bug, it's a feature since the 1970s.",
    "Please hold, your call is important to us.",
    "Have you tried turning the transmitter off and on again? Nobody dared.",
    "Roger. Nobody knows what, but roger.",
    "The buzzer: the world's longest-running one-note song.",
    "Another day, another buzz. At least it's consistent.",
    "It's not a drone, it's an enthusiast of the 109 Hz comb.",
    "If it stops, it's time to worry. If it buzzes, it's Tuesday.",
    "Dear buzzer, we love you too.",
    "Buzz buzz. Translation: nothing to see here.",
    "Beep? No. Buzz. Totally different.",
    "Somewhere a bored operator is pressing a key. Or a very patient relay.",
    "Hello from the other side of the band!",
    "That's a lot of buzz for a signal with no content.",
    "The SDR community wants to know your location. You won't tell, will you?",
    "Stay tuned. Literally. That's the whole programme.",
    "Is this thing on? Yes. Yes it is. Always.",
    "As reliable as a Swiss clock, only louder and less informative.",
    "A bee, a doorbell and a ham walk into a bar. The bee is a transmitter.",
    "My neighbour's drill sounds the same, and he has a licence too.",
    "Fun fact: this signal has outlived several of the radios which tuned to it.",
    "Insert coin to continue buzzing.",
    "Keep calm and listen to the buzz.",
    "73 de the buzzer. Or whatever it says.",
    "CQ CQ CQ de Buzzer. Not looking for contacts. Not looking for anything.",
    "Hum is where the heart is.",
    "If you can read this, you were listening.",
    "That one had personality.",
    "Is it a number station? No. Is it a weather report? No. Is it nice? Also no, but it's loyal.",
    "Pop quiz: what does the buzzer say? Bzzzt. Correct.",
    "Another buzz for the logbook: QSO count remains 0.",
    "Not in the ADIF spec, not in the QSO log, always in our hearts.",
    "Honey, I'm home. Bzzzt.",
    "The fridge hums, the buzzer buzzes: both are cooler than they seem.",
    "Mmm, 4625 kHz tonight. Tastes like propagation.",
    "Rumour has it that behind the buzz there is a very big kettle.",
    "Is this a test? It's been the same test since 1976.",
    "We interrupt this silence to bring you more buzzing.",
)


class BuzzerDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        center_hz: float = 1300.0,
        waterfall_half_span_hz: int = 1000,
        now=None,
        rng: random.Random | None = None,
    ) -> None:
        """`now`: returns the aware time printed in front of the jokes."""
        self.sample_rate = sample_rate
        self.waterfall_half_span_hz = waterfall_half_span_hz
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._rng = rng or random.Random()
        # CwDecoderCore-compatible no-op knobs.
        self.squelch_ratio = 0.0
        self.detection_bin_span = 1.0
        self.auto_bandwidth = False
        self.manual_wpm: float | None = None

        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._sos = butter(4, BAND_HZ, "bandpass", fs=RATE, output="sos")
        self._spectrum = SpectrumAnalyzer(sample_rate=RATE)
        self._spectrum_window = np.zeros(self._spectrum.fft_size, dtype=np.float32)
        self._spectrum_accumulated = 0
        self._center_hz = float(center_hz)
        self.reset_decoder()

    @property
    def target_pitch_hz(self) -> float:
        return self._center_hz

    @target_pitch_hz.setter
    def target_pitch_hz(self, hz: float) -> None:
        self._center_hz = float(hz)  # only the waterfall's marker

    @property
    def effective_bandwidth_hz(self) -> float:
        return BAND_HZ[1] - BAND_HZ[0]

    @property
    def current_wpm(self) -> float:
        return 0.0

    @property
    def squelch_open(self) -> bool:
        """Whether a buzz is on."""
        return self._buzzing

    def reset_decoder(self) -> None:
        self._zi = sosfilt_zi(self._sos) * 0.0
        self._tail = np.zeros(0)  # filtered samples not yet in a frame
        self._history = np.zeros(2 * MAX_PERIOD)
        self._run = 0  # periodic frames in a row
        self._run_period = 0.0
        self._quiet = 0  # frames without a buzz, while one is on
        self._buzzing = False
        self.count = 0
        self._deck: list[str] = []

    # -- processing -------------------------------------------------------

    def process_block(self, samples: np.ndarray) -> ProcessedBlock:
        decimated = self._decimator.process(samples)
        filtered, self._zi = sosfilt(self._sos, decimated.astype(np.float64), zi=self._zi)
        text = ""
        data = np.concatenate([self._tail, filtered])
        n_frames = len(data) // FRAME
        for k in range(n_frames):
            text += self._frame(data[k * FRAME : (k + 1) * FRAME])
        self._tail = data[n_frames * FRAME :]
        return ProcessedBlock(
            decoded_text=text,
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=self._buzzing,
        )

    def _frame(self, frame: np.ndarray) -> str:
        score, period = periodicity(self._history, frame)
        self._history = np.concatenate([self._history, frame])[-len(self._history) :]
        periodic = score >= MIN_SCORE
        if periodic and self._run and abs(period - self._run_period) <= PERIOD_TOLERANCE:
            self._run += 1
        elif periodic:
            self._run, self._run_period = 1, float(period)
        else:
            self._run = 0
        if self._buzzing:
            self._quiet = 0 if self._run else self._quiet + 1
            if self._quiet >= HOLD_FRAMES:
                self._buzzing = False
            return ""
        if self._run >= START_FRAMES:
            self._buzzing, self._quiet = True, 0
            self.count += 1
            return f"{self._now():%H:%M:%S %Z}  BZZZT #{self.count}  {self._joke()}\n"
        return ""

    def _joke(self) -> str:
        """All of them once, in a random order, before any is repeated."""
        if not self._deck:
            self._deck = list(JOKES)
            self._rng.shuffle(self._deck)
        return self._deck.pop()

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


def periodicity(history: np.ndarray, frame: np.ndarray) -> tuple[float, int]:
    """(score, period in samples) of the best period in MIN_PERIOD..MAX_PERIOD:
    the correlation of `frame` with itself delayed by P and by 2P (taken from
    `history` before it), averaged. 0 for silence."""
    data = np.concatenate([history[-2 * MAX_PERIOD :], frame])
    start = len(data) - len(frame)
    now = data[start:]
    energy = float(np.dot(now, now))
    if energy < 1e-12:
        return 0.0, 0
    def correlation(lag: int, k: int) -> float:
        past = data[start - k * lag : len(data) - k * lag]
        return float(np.dot(now, past)) / np.sqrt(energy * float(np.dot(past, past)) + 1e-30)

    best_score, best_lag = 0.0, 0
    for lag in range(MIN_PERIOD, MAX_PERIOD + 1):
        score = 0.5 * (correlation(lag, 1) + correlation(lag, 2))
        if score > best_score:
            best_score, best_lag = score, lag
    # A steady tone repeats (or inverts) at half the period as well; a buzz does not.
    if best_lag and abs(correlation(best_lag // 2, 1)) > HALF_PERIOD_MAX * best_score:
        return 0.0, 0
    return best_score, best_lag
