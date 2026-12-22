"""Synthetic Morse audio generator, for decoder tests only.

Deliberately independent from hamdigirobot.tx.encoder (added in milestone 5):
if the decoder tests validated against the exact same code that drives the
TX encoder, a shared bug in the timing logic could cancel itself out.
"""

from __future__ import annotations

import numpy as np

from hamdigirobot.decoder.morse_table import CHAR_TO_MORSE
from hamdigirobot.modes.ccir476 import ALPHA, REP, encode_text

RAMP_MS = 4.0  # raised-cosine edge ramp, avoids key-click artifacts


def _element_durations_ms(text: str, wpm: float) -> list[tuple[bool, float]]:
    """Return a list of (is_mark, duration_ms) elements for `text` at `wpm`,
    using standard 1x/3x/7x dot/dash/gap timing."""
    dot_ms = 1200.0 / wpm
    dash_ms = 3 * dot_ms
    intra_gap_ms = dot_ms
    char_gap_ms = 3 * dot_ms
    word_gap_ms = 7 * dot_ms

    elements: list[tuple[bool, float]] = []
    words = text.upper().split(" ")
    for word_index, word in enumerate(words):
        for char_index, char in enumerate(word):
            morse = CHAR_TO_MORSE.get(char)
            if morse is None:
                continue
            for symbol_index, symbol in enumerate(morse):
                if symbol_index > 0:
                    elements.append((False, intra_gap_ms))
                elements.append((True, dash_ms if symbol == "-" else dot_ms))
            if char_index < len(word) - 1:
                elements.append((False, char_gap_ms))
        if word_index < len(words) - 1:
            elements.append((False, word_gap_ms))
    return elements


def generate_morse_audio(
    text: str,
    wpm: float,
    pitch_hz: float,
    sample_rate: int,
    amplitude: float = 0.6,
    jitter: float = 0.0,
    noise_amplitude: float = 0.0,
    seed: int = 0,
    trailing_silence_ms: float | None = None,
) -> np.ndarray:
    """Render `text` as a mono float32 CW audio buffer.

    `jitter` (0.0-1.0) randomly perturbs each element's duration by up to
    +/-jitter*100% to simulate an inconsistent hand-keyer's fist.
    `noise_amplitude` adds Gaussian noise to simulate QRM/QRN.
    `trailing_silence_ms` defaults to comfortably more than one word-gap at
    the given `wpm`, so the decoder's final character actually gets flushed
    (a character only flushes on the *next* gap; without trailing silence,
    audio ending mid-mark would silently drop the last character).
    """
    rng = np.random.default_rng(seed)
    elements = _element_durations_ms(text, wpm)

    if trailing_silence_ms is None:
        dot_ms = 1200.0 / wpm
        trailing_silence_ms = 8 * dot_ms + 200.0
    elements.append((False, trailing_silence_ms))

    chunks: list[np.ndarray] = []
    for is_mark, duration_ms in elements:
        if jitter > 0:
            duration_ms *= 1.0 + rng.uniform(-jitter, jitter)
        n_samples = max(1, int(sample_rate * duration_ms / 1000.0))
        if is_mark:
            t = np.arange(n_samples) / sample_rate
            tone = amplitude * np.sin(2 * np.pi * pitch_hz * t)
            ramp_samples = min(int(sample_rate * RAMP_MS / 1000.0), n_samples // 2)
            if ramp_samples > 0:
                ramp = 0.5 * (1 - np.cos(np.pi * np.arange(ramp_samples) / ramp_samples))
                tone[:ramp_samples] *= ramp
                tone[-ramp_samples:] *= ramp[::-1]
            chunks.append(tone.astype(np.float32))
        else:
            chunks.append(np.zeros(n_samples, dtype=np.float32))

    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    if noise_amplitude > 0:
        audio = audio + rng.normal(0, noise_amplitude, size=audio.shape).astype(np.float32)
    return audio


def synthesize_sitor_b(text, center_hz, sample_rate, reverse=False, phasing=20):
    """SITOR-B audio: `text` in CCIR 476 with mode B's time diversity, after
    `phasing` DX/RX pairs, as 100 baud FSK with 170 Hz shift."""
    dx = [REP] * phasing + encode_text(text) + [ALPHA] * 2
    codes = []
    for j, code in enumerate(dx + [ALPHA] * 2):
        codes.append(code if j < len(dx) else ALPHA)
        codes.append(dx[j - 2] if j - 2 >= phasing else ALPHA)
    bits = np.array([code >> i & 1 for code in codes for i in range(7)], dtype=bool)
    keyed = np.repeat(bits != reverse, sample_rate // 100)
    frequency = center_hz + np.where(keyed, 85.0, -85.0)
    return (0.8 * np.sin(2 * np.pi * np.cumsum(frequency) / sample_rate)).astype(np.float32)


def synthesize_serial_modem(seconds, sample_rate, frame_symbols=256, carrier_hz=1800.0, baud=2400, seed=2):
    """8PSK like STANAG 4285: each frame is 80 fixed sync symbols, then data
    with three blocks of 16 fixed probe symbols. `frame_symbols` 0: all data."""
    rng = np.random.default_rng(seed)
    count = int(seconds * baud)
    symbols = rng.integers(0, 8, count)
    if frame_symbols:
        sync = 4 * rng.integers(0, 2, 80)
        probe = rng.integers(0, 8, 16)
        for start in range(0, count - frame_symbols, frame_symbols):
            symbols[start : start + 80] = sync
            for block in range(3):
                at = start + 112 + 48 * block
                symbols[at : at + 16] = probe
    n = int(seconds * sample_rate)
    t = np.arange(n) / sample_rate
    held = np.exp(2j * np.pi * symbols / 8)[np.minimum((t * baud).astype(int), count - 1)]
    # Pulse shaping: keep it within the 3 kHz channel.
    spectrum = np.fft.fft(held)
    spectrum[np.abs(np.fft.fftfreq(n, 1.0 / sample_rate)) > 0.6 * baud] = 0.0
    wave = np.real(np.fft.ifft(spectrum) * np.exp(2j * np.pi * carrier_hz * t))
    return 0.8 * wave / np.abs(wave).max()


def synthesize_wefax(levels, sample_rate, center_hz=1900.0, lpm=120):
    """WEFAX audio from brightness rows (0 black .. 1 white), one per line."""
    levels = np.atleast_2d(levels)
    line_seconds = 60.0 / lpm
    t = np.arange(int(round(len(levels) * line_seconds * sample_rate))) / sample_rate
    pixel = (t / line_seconds * levels.shape[1]).astype(int)
    brightness = levels.ravel()[np.minimum(pixel, levels.size - 1)]
    frequency = center_hz + (brightness - 0.5) * 800.0
    return (0.8 * np.sin(2 * np.pi * np.cumsum(frequency) / sample_rate)).astype(np.float32)


def synthesize_ardop(sample_rate, center_hz=1500.0, frames=6, leader=True, data_symbols=10, seed=4):
    """Bursts like ARDOP's short 200 Hz frames (not its real coding): a two
    tone leader, then 50 Bd 4FSK with 50 Hz between the tones."""
    rng = np.random.default_rng(seed)
    per = sample_rate // 50

    def tone(hz, count):
        return np.sin(2 * np.pi * hz * np.arange(count) / sample_rate)

    gap = np.zeros(sample_rate * 6 // 10)
    parts = [gap]
    for _ in range(frames):
        if leader:
            parts.append(0.4 * (tone(center_hz - 25, 10 * per) + tone(center_hz + 25, 10 * per)))
        parts += [0.8 * tone(center_hz - 75 + 50 * s, per) for s in rng.integers(0, 4, data_symbols)]
        parts.append(gap)
    return np.concatenate(parts).astype(np.float32)
