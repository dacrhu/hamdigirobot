"""SITOR-B (AMTOR FEC, NAVTEX) receive pipeline: 100 baud FSK with 170 Hz
shift -> bits -> CCIR 476 characters -> text. Receive only. Qt-free, with the
same interface as the other decoder cores.

Bits
----
Each tone is integrated over a sliding window of one bit, giving the soft value
d = (E_high - E_low) / (E_high + E_low), weighted down where the two are weaker
than usual: noise during a fade must not outvote the other copy. The transmission is continuous, with
no start bits, so the bit clock comes from d's zero crossings: they are half a
bit after the bit boundaries, and their averaged phase says where to sample d
so that the window covers exactly one bit. (A loop correcting each crossing's
error instead can hang for seconds halfway between two clock phases.)

Characters
----------
7 bits each, four of one kind and three of the other. In mode B every character
is sent twice: in a DX position and, five positions later, in an RX position.
Synchronising means finding the bit where characters start (most of them then
have the right bit count), the polarity (which tone is B: the radio's sideband
may swap them) and which positions are RX (they repeat the DX ones, or are
ALPHA to the DX REP while phasing). The two copies' soft values are added and
the closest valid code is taken.

There is no level squelch: without that synchronisation nothing is printed.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE, StreamingDecimator
from hamdigirobot.modes.ccir476 import ALPHA, CONTROLS, REP, Ccir476Decoder

BAUD = 100.0
SHIFT_HZ = 170.0
BIT = int(PROCESSING_SAMPLE_RATE / BAUD)  # samples
HOP = BIT // 8
LEVEL_MEMORY = 0.99  # of the usual tone energy: about 1 s of hops
CLOCK_MEMORY = 0.9  # weight of the earlier crossings in the bit clock's phase
REPEAT_OFFSET = 5  # characters between the DX and RX copies
SYNC_CHARS = 21  # looked at to synchronise (1.5 s)
SYNC_VALID = 16  # of which this many must have the right bit count
SYNC_MATCHES = 5  # of the 8 RX positions checked in them
QUALITY_CHARS = 16
LOSE_BELOW = 7  # valid ones among the last QUALITY_CHARS
PRINT_VALID = 5  # ... and among the last 8, to print anything
BAD_MARGIN = 0.25  # neither copy valid and the decision this close: "*"
ERROR_CHAR = "*"

_WEIGHTS = 1 << np.arange(7)


def _codes(soft: np.ndarray) -> np.ndarray:
    """Hard decision of soft values shaped (..., 7), sent LSB first."""
    return (soft > 0) @ _WEIGHTS


def _is_valid(soft: np.ndarray) -> np.ndarray:
    return (soft > 0).sum(axis=-1) == 4


class SitorDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        center_hz: float = 1700.0,
        waterfall_half_span_hz: int = 1000,
    ) -> None:
        """`center_hz`: the middle of the two tones."""
        self.sample_rate = sample_rate
        self.waterfall_half_span_hz = waterfall_half_span_hz
        # CwDecoderCore-compatible no-op knobs.
        self.squelch_ratio = 0.0
        self.detection_bin_span = 1.0
        self.auto_bandwidth = False
        self.manual_wpm: float | None = None

        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._text = Ccir476Decoder()
        self._spectrum = SpectrumAnalyzer(sample_rate=PROCESSING_SAMPLE_RATE)
        self._spectrum_window = np.zeros(self._spectrum.fft_size, dtype=np.float32)
        self._spectrum_accumulated = 0
        self._center_hz = float(center_hz)
        self._pending_center: float | None = None
        #: Characters received in synchronisation so far (mode detection).
        self.synced_characters = 0
        #: DX/RX pairs seen in synchronisation, and those whose copies agreed.
        self.pairs = 0
        self.agreeing_pairs = 0
        self._reset_stream_state()

    @property
    def target_pitch_hz(self) -> float:
        return self._center_hz if self._pending_center is None else self._pending_center

    @target_pitch_hz.setter
    def target_pitch_hz(self, hz: float) -> None:
        self._pending_center = float(hz)  # applied by process_block's thread

    @property
    def effective_bandwidth_hz(self) -> float:
        return SHIFT_HZ + 2.0 * BAUD

    @property
    def current_wpm(self) -> float:
        return 0.0

    @property
    def squelch_open(self) -> bool:
        """Whether it is synchronised to a transmission."""
        return self._synced

    def reset_decoder(self) -> None:
        self._text.reset()
        self._reset_stream_state()

    def _reset_stream_state(self) -> None:
        self._total = 0  # decimated samples consumed
        self._tail = np.zeros((2, 0), dtype=np.complex128)
        self._last: tuple[float, float] | None = None  # (time, d) of the last hop
        self._next_bit = float(BIT)  # when d is to be sampled next
        self._clock = 0j  # average of the zero crossings' phases within a bit
        self._level = 0.0  # average energy of the two tones together
        self._bits: deque[float] = deque(maxlen=7 * SYNC_CHARS)
        self._lose_sync()

    def _lose_sync(self) -> None:
        self._synced = False
        self._chars: deque[np.ndarray] = deque(maxlen=REPEAT_OFFSET + 1)
        self._valid: deque[bool] = deque(maxlen=QUALITY_CHARS)
        self._pending: list[float] = []  # bits of the character being received
        self._index = 0  # of the next character, counted from the sync window
        self._rx_parity = 0
        self._polarity = 1.0

    # -- processing -------------------------------------------------------

    def process_block(self, samples: np.ndarray) -> ProcessedBlock:
        if self._pending_center is not None:
            center, self._pending_center = self._pending_center, None
            if center != self._center_hz:
                self._center_hz = center
                self._text.reset()
                self._reset_stream_state()
        decimated = self._decimator.process(samples)
        text = "".join(self._feed_bit(bit) for bit in self._demodulate(decimated))
        return ProcessedBlock(
            decoded_text=text,
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=self.squelch_open,
        )

    def _demodulate(self, decimated: np.ndarray) -> list[float]:
        """The soft bits (+: the higher tone) completed by these samples."""
        n = len(decimated)
        if n == 0:
            return []
        tones = self._center_hz + np.array([SHIFT_HZ / 2.0, -SHIFT_HZ / 2.0])
        idx = np.arange(self._total, self._total + n)
        mixed = decimated[None, :] * np.exp(-2j * np.pi * tones[:, None] * idx[None, :] / PROCESSING_SAMPLE_RATE)
        mixed = np.concatenate([self._tail, mixed], axis=1)
        start = self._total - self._tail.shape[1]
        cum = np.concatenate([np.zeros((2, 1)), np.cumsum(mixed, axis=1)], axis=1)
        new_total = self._total + n
        ends = np.arange((self._total // HOP + 1) * HOP, new_total + 1, HOP)
        ends = ends[ends - BIT >= start]
        hi = ends - start
        energy = np.abs(cum[:, hi] - cum[:, hi - BIT]) ** 2
        total = energy[0] + energy[1]
        values = (energy[0] - energy[1]) / (total + 1e-12)
        self._tail = mixed[:, -BIT:]
        self._total = new_total

        bits = []
        for t, d, strength in zip(ends.tolist(), values.tolist(), total.tolist()):
            self._level = LEVEL_MEMORY * self._level + (1.0 - LEVEL_MEMORY) * strength
            d *= min(strength / (self._level + 1e-12), 1.0)
            if self._last is not None:
                t0, d0 = self._last
                if (d0 < 0) != (d < 0):
                    crossing = t0 + (t - t0) * d0 / (d0 - d)
                    self._clock = CLOCK_MEMORY * self._clock + np.exp(2j * np.pi * crossing / BIT)
                if t >= self._next_bit:
                    share = min(max((self._next_bit - t0) / (t - t0), 0.0), 1.0)
                    bits.append(d0 + share * (d - d0))
                    # The window is half over a new bit where d crosses zero.
                    wanted = np.angle(self._clock) / (2 * np.pi) * BIT + BIT / 2.0
                    error = (wanted - self._next_bit + BIT / 2.0) % BIT - BIT / 2.0
                    self._next_bit += BIT + min(max(error, -HOP), HOP)
            self._last = (t, d)
        return bits

    # -- characters -------------------------------------------------------

    def _feed_bit(self, bit: float) -> str:
        self._bits.append(bit)
        if not self._synced:
            return self._try_sync()
        self._pending.append(bit * self._polarity)
        if len(self._pending) < 7:
            return ""
        char, self._pending = np.array(self._pending), []
        self._chars.append(char)
        self._valid.append(bool(_is_valid(char)))
        index, self._index = self._index, self._index + 1
        if len(self._valid) == QUALITY_CHARS and sum(self._valid) < LOSE_BELOW:
            self._lose_sync()
            return ""
        self.synced_characters += 1
        if index % 2 != self._rx_parity or sum(list(self._valid)[-8:]) < PRINT_VALID:
            return ""
        self._count_pair(self._chars[0], char)
        return self._decode_pair(self._chars[0], char)

    def _try_sync(self) -> str:
        """Are the last SYNC_CHARS characters (ending with this bit) SITOR-B?"""
        if len(self._bits) < self._bits.maxlen:
            return ""
        soft = np.array(self._bits).reshape(SYNC_CHARS, 7)
        for polarity in (1.0, -1.0):
            chars = soft * polarity
            valid = _is_valid(chars)
            if valid.sum() < SYNC_VALID:
                continue
            codes = _codes(chars)
            later, earlier = codes[REPEAT_OFFSET:], codes[:-REPEAT_OFFSET]
            repeated = (later == earlier) & valid[REPEAT_OFFSET:]
            matching = repeated | ((later == ALPHA) & (earlier == REP))
            counts = [int(matching[p::2].sum()) for p in (0, 1)]
            best = int(np.argmax(counts))
            if counts[best] < SYNC_MATCHES or counts[best] < counts[1 - best] + 3:
                continue
            self._synced = True
            self._polarity = polarity
            self._rx_parity = (best + REPEAT_OFFSET) % 2
            self._index = SYNC_CHARS
            self.synced_characters += SYNC_CHARS
            self._chars.extend(chars[-self._chars.maxlen :])
            self._valid.extend(bool(v) for v in valid[-QUALITY_CHARS:])
            self.pairs += len(matching[best::2])
            self.agreeing_pairs += counts[best]
            # What was looked at is the message's start: print it too.
            return "".join(
                self._decode_pair(chars[n - REPEAT_OFFSET], chars[n])
                for n in range(REPEAT_OFFSET + best, SYNC_CHARS, 2)
                if valid[n] or valid[n - REPEAT_OFFSET]
            )
        return ""

    def _count_pair(self, dx: np.ndarray, rx: np.ndarray) -> None:
        dx_code, rx_code = int(_codes(dx)), int(_codes(rx))
        self.pairs += 1
        self.agreeing_pairs += bool(_is_valid(rx)) and (dx_code == rx_code or (dx_code, rx_code) == (REP, ALPHA))

    def _decode_pair(self, dx: np.ndarray, rx: np.ndarray) -> str:
        dx_code, rx_code = int(_codes(dx)), int(_codes(rx))
        if dx_code == REP or (rx_code == ALPHA and not _is_valid(dx)):
            return ""  # phasing
        soft = dx + rx
        order = np.argsort(soft)[::-1]
        code = int(_WEIGHTS[order[:4]].sum())
        if not (_is_valid(dx) or _is_valid(rx)) and soft[order[3]] - soft[order[4]] < BAD_MARGIN:
            return ERROR_CHAR
        return "" if code in CONTROLS else self._text.feed(code)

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
        if self._spectrum_accumulated < int(PROCESSING_SAMPLE_RATE * SPECTRUM_HOP_SECONDS):
            return None
        self._spectrum_accumulated = 0
        return self._spectrum.analyze(
            self._spectrum_window,
            center_hz=self._center_hz,
            half_span_hz=self.waterfall_half_span_hz,
        )
