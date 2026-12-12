"""Olivia / Contestia receive pipeline: audio -> tone energies -> soft bits ->
block decoding over every candidate timing and tuning -> text.

Qt-free and device-free (like `BpskDecoderCore`, whose tuning attributes it
mirrors so decoder.decoder.CwDecoder and ui.main_window can drive it).

These modes have no sync signal: the receiver finds the block boundary and
the tuning error by decoding every combination and keeping the one whose
Walsh decoding stands out the most.

- Every quarter symbol, an FFT gives the energy at all tone positions, for
  tuning offsets of up to +-SYNC_MARGIN FFT bins (half a tone spacing each).
  Per offset those energies become one soft value per bit.
- With the last L symbols of soft values a whole block is decoded (one
  Hadamard transform per character): signal = the winning Walsh function's
  size, noise = the energy of all the others.
- Both are averaged over SYNC_BLOCKS (fast: FAST_SYNC_BLOCKS) blocks for each (timing, offset). The
  best pair is the sync; half a block after its block ends, the oldest of the
  averaged blocks is printed, if signal/noise (of the average, and of that
  block) reaches the squelch threshold.

So text appears that many blocks minus half a block late (seconds up to tens
of seconds in the slow variants), and keeps coming after the signal ends.
"""

from __future__ import annotations

import numpy as np

from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE, StreamingDecimator
from hamdigirobot.modes.mfsk_code import code_spec, code_to_char, decoding_matrix, interleave_index, scramble_signs
from hamdigirobot.tx.mfsk_modulator import MfskParams

SLICES_PER_SYMBOL = 4
SYNC_MARGIN = 8  # FFT bins (= half tone spacings) searched either side
SYNC_BLOCKS = 4  # "sensitive": text is about 3.5 blocks late
FAST_SYNC_BLOCKS = 2  # "fast": about 1.5 blocks late
# A shorter average scatters more, so noise gets past the threshold more often.
FAST_THRESHOLD_FACTOR = 1.15
# The squelch slider (0..30) -> signal/noise threshold of the block decoder.
# Pure noise scores about 3; 0 on the slider switches the squelch off.
SQUELCH_SNR_BASE = 3.0
SQUELCH_SNR_PER_STEP = 0.1
BLOCK_SNR_FRACTION = 0.85  # of the threshold: each printed block on its own
STRONG_BLOCK_FACTOR = 2.0  # x threshold: printed even without the average


def _snr(signal: float, noise: float) -> float:
    return float(signal / np.sqrt(noise)) if noise > 1e-20 else 0.0


class MfskDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        params: MfskParams | None = None,
        waterfall_half_span_hz: int = 1000,
        squelch_ratio: float = 14.0,
        fast: bool = False,
    ) -> None:
        self.sample_rate = sample_rate
        self.waterfall_half_span_hz = waterfall_half_span_hz
        self.squelch_ratio = squelch_ratio
        # CwDecoderCore-compatible no-op knobs.
        self.detection_bin_span = 1.0
        self.auto_bandwidth = False
        self.manual_wpm: float | None = None

        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._spectrum = SpectrumAnalyzer(sample_rate=PROCESSING_SAMPLE_RATE)
        self._spectrum_window = np.zeros(self._spectrum.fft_size, dtype=np.float32)
        self._spectrum_hop_samples = int(PROCESSING_SAMPLE_RATE * SPECTRUM_HOP_SECONDS)
        self._spectrum_accumulated = 0

        self._pending: MfskParams | None = None
        self._params = params or MfskParams()
        self._sync_blocks = FAST_SYNC_BLOCKS if fast else SYNC_BLOCKS
        self._pending_sync_blocks: int | None = None
        self._configure()

    # -- configuration ----------------------------------------------------

    def set_params(self, params: MfskParams) -> None:
        """Safe to call from another thread than process_block's: applied at
        the start of the next block."""
        self._pending = params

    def set_fast(self, fast: bool) -> None:
        """Short (less sensitive) or long sync averaging. Thread-safe like
        set_params; a change restarts the reception."""
        self._pending_sync_blocks = FAST_SYNC_BLOCKS if fast else SYNC_BLOCKS

    @property
    def params(self) -> MfskParams:
        return self._pending or self._params

    @property
    def target_pitch_hz(self) -> float:
        """The centre frequency (what the pitch spinbox means here)."""
        return self.params.center_hz

    @target_pitch_hz.setter
    def target_pitch_hz(self, hz: float) -> None:
        p = self.params
        self._pending = MfskParams(float(hz), p.tones, p.bandwidth_hz, p.contestia)

    @property
    def effective_bandwidth_hz(self) -> float:
        return float(self.params.bandwidth_hz)

    @property
    def current_wpm(self) -> float:
        return 0.0

    @property
    def squelch_open(self) -> bool:
        return self.squelch_ratio <= 0.0 or self._open

    def reset_decoder(self) -> None:
        self._reset_stream_state()

    def _threshold(self) -> float:
        if self.squelch_ratio <= 0.0:
            return 0.0
        threshold = SQUELCH_SNR_BASE + SQUELCH_SNR_PER_STEP * self.squelch_ratio
        return threshold * (FAST_THRESHOLD_FACTOR if self._sync_blocks == FAST_SYNC_BLOCKS else 1.0)

    def _configure(self) -> None:
        p = self._params
        spec = code_spec(p.contestia)
        bps = p.bits_per_symbol
        self._symbol = int(round(PROCESSING_SAMPLE_RATE / p.spacing_hz))  # symbol period
        self._window = 2 * self._symbol  # FFT length: the transmitted envelope's
        self._hop = self._symbol // SLICES_PER_SYMBOL
        t = np.arange(self._window)
        self._shape = 0.5 - 0.5 * np.cos(2.0 * np.pi * t / self._window)

        # FFT bin of every (offset, tone) pair; bin spacing = spacing / 2.
        bin_hz = PROCESSING_SAMPLE_RATE / self._window
        first = int(round(p.first_tone_hz / bin_hz))
        offsets = np.arange(-SYNC_MARGIN, SYNC_MARGIN + 1)
        self._bins = np.clip(first + offsets[:, None] + 2 * np.arange(p.tones)[None, :], 0, self._window // 2)

        # Soft bit weights per tone: +1 where the tone's symbol has a 0 bit.
        symbols = np.arange(p.tones)
        for shift in (1, 2, 4, 8):
            symbols = symbols ^ (symbols >> shift)  # inverse Gray code
        self._bit_weights = np.array([1.0 - 2.0 * ((symbols >> b) & 1) for b in range(bps)]).T  # (tones, bps)

        length = spec.block_len
        self._length = length
        self._walsh = decoding_matrix(spec)
        self._scramble = scramble_signs(spec, bps)
        self._bit_index = interleave_index(spec, bps)
        self._phases = SLICES_PER_SYMBOL * length  # block timings, in hops
        self._reset_stream_state()

    def _reset_stream_state(self) -> None:
        n_off = self._bins.shape[0]
        bps = self._params.bits_per_symbol
        phases = self._phases
        self._tail = np.zeros(0, dtype=np.float64)
        self._filled = 0  # samples in _tail not yet analysed
        self._hop_count = 0
        self._soft = np.zeros((phases, n_off, bps))  # ring, one row per hop
        self._signal = np.zeros((self._sync_blocks, phases, n_off))
        self._noise = np.zeros((self._sync_blocks, phases, n_off))
        self._chars = np.zeros((self._sync_blocks, phases, n_off, bps), dtype=np.int16)
        self._signal_avg = np.zeros((phases, n_off))
        self._blocks_done = np.zeros(phases, dtype=np.int64)
        self._best_phase = 0
        self._best_offset = SYNC_MARGIN
        self._best_signal = 0.0
        self._open = False
        #: Highest sync signal/noise so far (mode_detect compares variants by it).
        self.best_sync_snr = 0.0
        self._last_was_cr = False
        self._escaped = False

    # -- processing -------------------------------------------------------

    def process_block(self, samples: np.ndarray) -> ProcessedBlock:
        if self._pending is not None or self._pending_sync_blocks is not None:
            params = self._pending or self._params
            blocks = self._pending_sync_blocks or self._sync_blocks
            self._pending = self._pending_sync_blocks = None
            if (params, blocks) != (self._params, self._sync_blocks):
                self._params, self._sync_blocks = params, blocks
                self._configure()
        decimated = self._decimator.process(samples)
        text = self._process_decoding(decimated)
        return ProcessedBlock(
            decoded_text=text,
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=self.squelch_open,
        )

    def _process_decoding(self, decimated: np.ndarray) -> str:
        data = np.concatenate([self._tail, decimated.astype(np.float64)])
        text = ""
        start = 0
        while start + self._window <= len(data):
            text += self._on_hop(data[start : start + self._window])
            start += self._hop
        self._tail = data[start:]
        return text

    def _on_hop(self, frame: np.ndarray) -> str:
        spectrum = np.fft.rfft(frame * self._shape)
        energy = (spectrum.real**2 + spectrum.imag**2)[self._bins]  # (offsets, tones)
        total = energy.sum(axis=1, keepdims=True)
        soft = (energy @ self._bit_weights) / np.where(total > 1e-20, total, 1.0)  # (offsets, bps)

        phases, length = self._phases, self._length
        phase = self._hop_count % phases
        self._hop_count += 1
        self._soft[phase] = soft
        if self._hop_count <= SLICES_PER_SYMBOL * (length - 1):
            return ""

        # The block ending with this hop: every SLICES_PER_SYMBOL-th row back.
        rows = (phase - SLICES_PER_SYMBOL * np.arange(length - 1, -1, -1)) % phases
        block = self._soft[rows]  # (time, offsets, bps)
        bps = self._bit_index.shape[0]
        deinterleaved = block[np.arange(length)[None, :], :, self._bit_index]  # (bps, time, offsets)
        deinterleaved = deinterleaved * self._scramble[:, :, None]
        walsh = deinterleaved.transpose(2, 0, 1) @ self._walsh  # (offsets, bps, L)

        magnitude = np.abs(walsh)
        peak_pos = magnitude.argmax(axis=2)
        peak = np.take_along_axis(walsh, peak_pos[:, :, None], axis=2)[:, :, 0]
        noise = (np.einsum("ofl,ofl->of", walsh, walsh) - peak**2) / (length - 1)
        chars = peak_pos + length * (peak < 0)

        slot = self._blocks_done[phase] % self._sync_blocks
        self._blocks_done[phase] += 1
        self._signal[slot, phase] = np.abs(peak).sum(axis=1) / bps
        self._noise[slot, phase] = noise.sum(axis=1) / bps
        self._chars[slot, phase] = chars
        signal_avg = self._signal[:, phase].mean(axis=0)
        self._signal_avg[phase] = signal_avg

        offset = int(signal_avg.argmax())
        if phase == self._best_phase or signal_avg[offset] > self._best_signal:
            self._best_phase, self._best_offset = phase, offset
            self._best_signal = float(signal_avg[offset])

        # Half a block after the best timing: decide about its oldest block.
        if (phase - self._best_phase) % phases != phases // 2:
            return ""
        return self._emit()

    def _emit(self) -> str:
        phase, offset = self._best_phase, self._best_offset
        if self._blocks_done[phase] < self._sync_blocks:
            return ""
        oldest = self._blocks_done[phase] % self._sync_blocks
        synced = _snr(self._best_signal, self._noise[:, phase, offset].mean())
        own = _snr(self._signal[oldest, phase, offset], self._noise[oldest, phase, offset])
        self.best_sync_snr = max(self.best_sync_snr, synced)
        threshold = self._threshold()
        self._open = synced >= threshold > 0.0
        # The block being printed must itself look like a block (else the
        # silence before a transmission prints junk once the sync average has
        # risen); a clearly strong one is printed even after the average has
        # fallen again (the last blocks of a transmission).
        if own < BLOCK_SNR_FRACTION * threshold or (synced < threshold and own < STRONG_BLOCK_FACTOR * threshold):
            return ""
        return "".join(self._to_text(int(c)) for c in self._chars[oldest, phase, offset])

    def _to_text(self, code: int) -> str:
        contestia = self._params.contestia
        # fldigi's 8-bit extension (DEL + low 7 bits): not supported, dropped.
        if not contestia and (code == 127 or self._escaped):
            self._escaped = code == 127
            return ""
        ch = code_to_char(code, contestia)
        if ch == "\r":
            self._last_was_cr = True
            return "\n"
        if not ch:
            return ""
        was_cr, self._last_was_cr = self._last_was_cr, False
        return "" if ch == "\n" and was_cr else ch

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
        if self._spectrum_accumulated < self._spectrum_hop_samples:
            return None
        self._spectrum_accumulated = 0
        return self._spectrum.analyze(
            self._spectrum_window,
            center_hz=self._params.center_hz,
            half_span_hz=self.waterfall_half_span_hz,
        )
