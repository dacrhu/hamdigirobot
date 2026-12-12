"""Olivia / Contestia modulator: text -> MFSK audio.

Pure numpy (no Qt/audio device), also the signal source of the decoder's
synthetic tests.

`tones` tones spaced bandwidth/tones apart around the centre frequency, one
tone per symbol, symbol rate = tone spacing. Each symbol's envelope is a
raised cosine two symbol times long, overlapping its neighbours by half. The
symbol value picks the tone through a Gray code. Like fldigi, a transmission
is framed by short tones on the two band edges.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from hamdigirobot.modes.mfsk_code import code_spec, encode_block, encode_text

SAMPLE_RATE = 48_000
AMPLITUDE = 0.8
EDGE_TONE_S = 0.256  # each of the four framing tones (low, high, low, high)
EDGE_FADE_S = 0.032
MIN_TONE_HZ = 50.0
MAX_AUDIO_HZ = 3500.0  # inside the receiver's passband


@dataclass(frozen=True)
class MfskParams:
    center_hz: float = 1500.0
    tones: int = 32
    bandwidth_hz: int = 1000
    contestia: bool = False

    @property
    def spacing_hz(self) -> float:
        """Tone spacing, which is also the symbol rate in baud."""
        return self.bandwidth_hz / self.tones

    @property
    def bits_per_symbol(self) -> int:
        return self.tones.bit_length() - 1

    @property
    def first_tone_hz(self) -> float:
        return self.center_hz - self.bandwidth_hz / 2.0 + self.spacing_hz / 2.0


def center_range(bandwidth_hz: int) -> tuple[int, int]:
    """Centre frequencies that keep the whole band inside the audio range."""
    half = bandwidth_hz // 2
    return max(300, half + 100), min(3000, int(MAX_AUDIO_HZ) - half - 100)


@dataclass
class MfskWaveform:
    samples: np.ndarray  # float32, mono
    sample_rate: int
    # (first_sample, text_index) -- when each source character starts.
    char_starts: list[tuple[int, int]]


def _edge_tones(params: MfskParams, sample_rate: int) -> np.ndarray:
    n = int(EDGE_TONE_S * sample_rate)
    fade = int(EDGE_FADE_S * sample_rate)
    envelope = np.ones(n)
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(fade) / fade)
    envelope[:fade] = ramp
    envelope[-fade:] = ramp[::-1]
    t = np.arange(n) / sample_rate
    half = params.bandwidth_hz / 2.0
    low, high = (
        AMPLITUDE * envelope * np.cos(2.0 * np.pi * max(f, MIN_TONE_HZ) * t)
        for f in (params.center_hz - half, params.center_hz + half)
    )
    return np.concatenate([low, high, low, high])


def symbol_stream(codes: list[int], params: MfskParams) -> np.ndarray:
    """Character codes -> symbol values, block by block. The message starts
    with one idle character, as fldigi's does."""
    spec, bps = code_spec(params.contestia), params.bits_per_symbol
    stream = [0, *codes]
    return np.concatenate([encode_block(stream[i : i + bps], spec, bps) for i in range(0, len(stream), bps)])


def modulate_symbols(symbols: np.ndarray, params: MfskParams, sample_rate: int, seed: int = 1) -> np.ndarray:
    sep = int(round(sample_rate / params.spacing_hz))
    length = 2 * sep
    shape = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(length) / length)
    out = np.zeros(sep * (len(symbols) + 1))
    t = np.arange(length)
    rng = np.random.default_rng(seed)
    phase = 0.0
    for k, symbol in enumerate(symbols):
        tone = int(symbol) ^ (int(symbol) >> 1)  # Gray code
        w = 2.0 * np.pi * (params.first_tone_hz + tone * params.spacing_hz) / sample_rate
        out[k * sep : k * sep + length] += shape * np.cos(phase + w * t)
        # Continue the carrier's phase, then jump +-90 degrees so that a
        # repeated tone does not turn into one long coherent carrier.
        phase = float(np.mod(phase + w * sep + rng.choice((-0.5, 0.5)) * np.pi, 2.0 * np.pi))
    # Two overlapping envelopes add up to at most 1.
    return AMPLITUDE * out


def synthesize(text: str, params: MfskParams, sample_rate: int = SAMPLE_RATE) -> MfskWaveform | None:
    """None when `text` has nothing sendable."""
    chars = encode_text(text, params.contestia)
    if not chars:
        return None
    data = modulate_symbols(symbol_stream([c for c, _ in chars], params), params, sample_rate)
    edge = _edge_tones(params, sample_rate)
    samples = np.concatenate([edge, data, edge])

    bps = params.bits_per_symbol
    block = code_spec(params.contestia).block_len * sample_rate / params.spacing_hz
    # A block carries its characters in parallel; spread them over its
    # duration so the progress highlight moves. +1: the leading idle.
    char_starts = [(len(edge) + int((i + 1) * block / bps), index) for i, (_, index) in enumerate(chars)]
    return MfskWaveform(samples=samples.astype(np.float32), sample_rate=sample_rate, char_starts=char_starts)
