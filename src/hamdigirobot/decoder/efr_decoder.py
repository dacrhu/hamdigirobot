"""EFR long wave ripple control (HGA22, DCF49, DCF39) receive pipeline: FSK
-> serial characters -> checked telegrams -> text. Receive only. Qt-free, with
the same interface as the other decoder cores.

On air
------
200 baud FSK with 340 Hz shift, asynchronous characters: a start bit, 8 data
bits (LSB first), even parity, a stop bit. The idle (mark, 1) is the lower
frequency. Telegrams are IEC 60870-5 FT 1.2 frames:

    68 L L 68 <L bytes of user data> <their sum mod 256> 16

The user data begins with the control, address and CI fields. Every 10 s one
with address and CI 0 carries the time: 7 bytes like CP56Time2a, except that
the seconds are in the upper 6 bits of the first word (as received from
HGA22). The others are switching telegrams: not interpreted, and printed as
bytes only if asked for.

The sideband may swap the tones, so both polarities are decoded; only telegrams
with a right length, parity and checksum are printed, so there is no squelch.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np

from hamdigirobot.decoder.decoder import SPECTRUM_HOP_SECONDS, ProcessedBlock
from hamdigirobot.dsp.spectrum import SpectrumAnalyzer, SpectrumSlice
from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE, StreamingDecimator

BAUD = 200.0
SHIFT_HZ = 340.0
BIT = int(PROCESSING_SAMPLE_RATE / BAUD)  # samples
CHAR = 11 * BIT  # start, 8 data, parity, stop
MAX_GAP = 2 * CHAR  # between the characters of a telegram
OPEN_SECONDS = 25.0  # the "squelch" stays open this long after a telegram
#: A larger difference from the computer's clock is reported.
CLOCK_TOLERANCE = timedelta(seconds=3)
_CET = timezone(timedelta(hours=1), "CET")
_CEST = timezone(timedelta(hours=2), "CEST")
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def parse_time(user_data: bytes) -> datetime | None:
    """The time a telegram carries; None: it is not a valid time telegram."""
    if len(user_data) != 10 or user_data[1] != 0 or user_data[2] != 0:
        return None
    low, high, minute, hour, day, month, year = user_data[3:]
    if minute & 0x80:  # "invalid time"
        return None
    try:
        return datetime(
            2000 + (year & 0x7F), month & 0x0F, day & 0x1F, hour & 0x1F, minute & 0x3F, high >> 2,
            tzinfo=_CEST if hour & 0x80 else _CET,
        )
    except ValueError:
        return None


class _Framer:
    """One polarity: soft bits -> characters -> telegrams."""

    def __init__(self) -> None:
        self._bits = np.zeros(0, dtype=bool)
        self._offset = 0  # index of _bits[0] in the stream
        self._bytes = bytearray()
        self._end = 0  # of the last character

    def feed(self, bits: np.ndarray) -> list[bytes]:
        """`bits`: one decision per sample. Returns telegrams' user data."""
        b = self._bits = np.concatenate([self._bits, bits])
        frames: list[bytes] = []
        i = 0
        # Falling edges: possible start bits.
        for edge in np.flatnonzero(b[:-1] & ~b[1:]) + 1:
            if edge < i:
                continue
            if edge + CHAR > len(b):
                i = edge - 1
                break
            sampled = b[edge + BIT // 2 : edge + CHAR : BIT]
            if sampled[0] or not sampled[10] or np.count_nonzero(sampled[1:10]) % 2:
                continue  # no start or stop bit, or wrong parity
            if self._offset + edge - self._end > MAX_GAP:
                self._bytes.clear()
            self._bytes.append(int(np.packbits(sampled[1:9], bitorder="little")[0]))
            self._end = self._offset + edge + CHAR
            frames += self._take_frames()
            i = edge + CHAR - BIT // 2  # the next start bit may follow at once
        else:
            i = max(i, len(b) - 1)
        self._bits = b[i:]
        self._offset += i
        return frames

    def _take_frames(self) -> list[bytes]:
        data, frames = self._bytes, []
        while data:
            if data[0] != 0x68 or (len(data) >= 4 and (data[3] != 0x68 or data[1] != data[2])):
                del data[0]
                continue
            if len(data) < 4 or len(data) < data[1] + 6:
                break
            length = data[1]
            user = bytes(data[4 : 4 + length])
            if data[5 + length] != 0x16 or sum(user) & 0xFF != data[4 + length]:
                del data[0]
                continue
            frames.append(user)
            del data[: length + 6]
        return frames


class EfrDecoderCore:
    def __init__(
        self,
        sample_rate: int,
        center_hz: float = 1500.0,
        waterfall_half_span_hz: int = 1000,
        now=None,
        show_other: bool = False,
    ) -> None:
        """`center_hz`: the middle of the two tones. `now`: returns the aware
        computer time the received one is compared with. `show_other`: print the
        telegrams which don't carry the time too."""
        self.show_other = show_other
        self.sample_rate = sample_rate
        self.waterfall_half_span_hz = waterfall_half_span_hz
        self._now = now or (lambda: datetime.now(timezone.utc))
        # CwDecoderCore-compatible no-op knobs.
        self.squelch_ratio = 0.0
        self.detection_bin_span = 1.0
        self.auto_bandwidth = False
        self.manual_wpm: float | None = None

        self._decimator = StreamingDecimator(input_rate=sample_rate)
        self._spectrum = SpectrumAnalyzer(sample_rate=PROCESSING_SAMPLE_RATE)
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
        return SHIFT_HZ + 2.0 * BAUD

    @property
    def current_wpm(self) -> float:
        return 0.0

    @property
    def squelch_open(self) -> bool:
        """Whether a telegram has been received lately."""
        return self._last_frame is not None and self._total - self._last_frame < OPEN_SECONDS * PROCESSING_SAMPLE_RATE

    def reset_decoder(self) -> None:
        self._total = 0  # decimated samples consumed
        self._tail = np.zeros((2, 0), dtype=np.complex128)
        self._framers = (_Framer(), _Framer())  # lower tone is 1, or the higher
        self._last_frame: int | None = None
        #: Telegrams received (mode detection).
        self.telegrams = 0

    # -- processing -------------------------------------------------------

    def process_block(self, samples: np.ndarray) -> ProcessedBlock:
        if self._pending_center is not None:
            center, self._pending_center = self._pending_center, None
            if center != self._center_hz:
                self._center_hz = center
                self.reset_decoder()
        decimated = self._decimator.process(samples)
        text = ""
        if len(decimated):
            low = self._demodulate(decimated)
            for framer, bits in zip(self._framers, (low, ~low)):
                for user in framer.feed(bits):
                    self._last_frame = self._total
                    self.telegrams += 1
                    text += self._format(user)
        return ProcessedBlock(
            decoded_text=text,
            spectrum_slice=self._process_spectrum(decimated),
            wpm=None,
            squelch_open=self.squelch_open,
        )

    def _demodulate(self, decimated: np.ndarray) -> np.ndarray:
        """Per sample: is the lower tone the stronger over the last bit?"""
        n = len(decimated)
        tones = self._center_hz + np.array([-SHIFT_HZ / 2.0, SHIFT_HZ / 2.0])
        idx = np.arange(self._total, self._total + n)
        mixed = decimated[None, :] * np.exp(-2j * np.pi * tones[:, None] * idx[None, :] / PROCESSING_SAMPLE_RATE)
        kept = self._tail.shape[1]
        mixed = np.concatenate([self._tail, mixed], axis=1)
        cum = np.concatenate([np.zeros((2, 1)), np.cumsum(mixed, axis=1)], axis=1)
        ends = np.arange(kept + 1, kept + n + 1)
        energy = np.abs(cum[:, ends] - cum[:, np.maximum(ends - BIT, 0)]) ** 2
        self._tail = mixed[:, -BIT:]
        self._total += n
        return energy[0] > energy[1]

    def _format(self, user: bytes) -> str:
        time = parse_time(user)
        if time is None:
            if not self.show_other:
                return ""
            head = user[:3].hex(" ").upper()
            return f"  telegram  {head} : {user[3:].hex(' ').upper()}\n"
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
        if self._spectrum_accumulated < int(PROCESSING_SAMPLE_RATE * SPECTRUM_HOP_SECONDS):
            return None
        self._spectrum_accumulated = 0
        return self._spectrum.analyze(
            self._spectrum_window,
            center_hz=self._center_hz,
            half_span_hz=self.waterfall_half_span_hz,
        )
