"""Recognising signals HAM Digi Robot can't decode, so that mode detection can
at least name them. Only ones with a clear signature are attempted:

- FT8 / FT4: frequency shifting at their own symbol rate, constant power,
- SSTV: 1200 Hz sync pulses at a known line period,
- voice: several harmonics of a low pitch at once,
- any of FT8 / FT4 / WSPR: the rig is on their well-known frequency.

Input is 8 kHz audio. Qt-free.
"""

from __future__ import annotations

import numpy as np

from hamdigirobot.dsp.tone_detector import PROCESSING_SAMPLE_RATE as RATE

# Well-known USB dial frequencies (kHz).
DIAL_KHZ = {
    "FT8": (1840, 3573, 5357, 7074, 10136, 14074, 18100, 21074, 24915, 28074, 50313),
    "FT4": (3575, 7047.5, 10140, 14080, 18104, 21140, 24919, 28180, 50318),
    "WSPR": (1836.6, 3568.6, 5287.2, 7038.6, 10138.7, 14095.6, 18104.6, 21094.6, 24924.6, 28124.6),
}
DIAL_TOLERANCE_HZ = 200

# Line periods (seconds) of the common SSTV modes.
SSTV_LINES = {
    "Robot 36": 0.150,
    "Martin M2": 0.2268,
    "Scottie S2": 0.2777,
    "Robot 72": 0.300,
    "Scottie S1": 0.4282,
    "Martin M1": 0.4464,
    "PD120": 0.5085,
    "PD90": 0.7032,
    "PD180": 0.7541,
    "PD240": 1.000,
}


def mode_for_dial(dial_hz: float | None) -> str | None:
    """The mode the rig's frequency is reserved for, by convention."""
    if dial_hz is None:
        return None
    for name, frequencies in DIAL_KHZ.items():
        if any(abs(dial_hz - khz * 1000.0) <= DIAL_TOLERANCE_HZ for khz in frequencies):
            return name
    return None


def analytic_band(x: np.ndarray, center_hz: float, half_width_hz: float) -> np.ndarray:
    """Complex signal of the band center +- half_width, shifted to 0 Hz."""
    mixed = x * np.exp(-2j * np.pi * center_hz * np.arange(len(x)) / RATE)
    spectrum = np.fft.fft(mixed)
    f = np.abs(np.fft.fftfreq(len(x), 1.0 / RATE))
    # Raised-cosine edge: a brick wall would ring around every key edge.
    taper = np.clip((f - half_width_hz) / (0.5 * half_width_hz), 0.0, 1.0)
    return np.fft.ifft(spectrum * (0.5 + 0.5 * np.cos(np.pi * taper)))


def _frequency(z: np.ndarray) -> np.ndarray:
    """Instantaneous frequency (Hz, relative to the band's centre)."""
    return np.angle(z[1:] * np.conj(z[:-1])) * RATE / (2 * np.pi)


def find_ft(x: np.ndarray, carrier: float) -> str | None:
    """"FT8" / "FT4" when the narrow signal at `carrier` is one."""
    for name, baud, half_width in (("FT8", 6.25, 40.0), ("FT4", 20.833, 70.0)):
        z = analytic_band(x, carrier, half_width)
        env = np.abs(z)
        on = env > 0.5 * np.percentile(env, 90)
        # Constant power while sending, and on for most of a time slot.
        if on.mean() < 0.3 or env[on].std() > 0.3 * env[on].mean():
            continue
        frequency = _frequency(z)
        valid = on[1:] & on[:-1]
        frequency = np.where(valid, frequency, 0.0)
        smooth = np.convolve(frequency, np.ones(80) / 80, mode="same")
        spread = np.percentile(smooth[valid], 95) - np.percentile(smooth[valid], 5)
        if spread < 12:
            continue  # a steady carrier
        # The frequency moves at the symbol boundaries: a line at the baud rate.
        step = int(0.25 * RATE / baud)
        change = np.abs(smooth[step:] - smooth[:-step])
        change[~(valid[step:] & valid[:-step])] = 0.0
        change = (change - change.mean()) * np.hanning(len(change))
        spectrum = np.abs(np.fft.rfft(change, 4 * len(change)))
        f = np.fft.rfftfreq(4 * len(change), 1.0 / RATE)
        line = spectrum[np.abs(f - baud) <= 0.01 * baud].max()
        if line > 4.5 * np.median(spectrum[(f >= 0.6 * baud) & (f <= 1.4 * baud)]):
            return name
    return None


def find_sstv(x: np.ndarray) -> str | None:
    """The SSTV mode's name when there are line sync pulses."""
    z = analytic_band(x, 1700.0, 650.0)  # 1050 .. 2350 Hz
    frequency = 1700.0 + np.convolve(_frequency(z), np.ones(16) / 16, mode="same")
    low = np.concatenate([[False], frequency < 1330.0, [False]])
    edges = np.flatnonzero(np.diff(low.astype(np.int8)))
    starts, lengths = edges[::2], edges[1::2] - edges[::2]
    syncs = starts[(lengths >= 0.002 * RATE) & (lengths <= 0.030 * RATE)]
    if len(syncs) < 6 or np.median(frequency) < 1400:
        return None
    gaps = np.diff(syncs) / RATE
    for name, period in SSTV_LINES.items():
        matching = np.abs(gaps - period) <= 0.006 * period + 0.001
        if matching.sum() >= 5 and matching.mean() >= 0.6:
            return name
    return None


def is_voice(x: np.ndarray) -> bool:
    """Speech: many frames with a comb of harmonics 70..350 Hz apart."""
    size = 512
    window = np.hanning(size)
    frames = [x[i : i + size] * window for i in range(0, len(x) - size, size // 2)]
    spectra = np.abs(np.fft.rfft(frames, 4 * size, axis=1)) ** 2
    frequencies = np.fft.rfftfreq(4 * size, 1.0 / RATE)
    energy = spectra.sum(axis=1)
    active = np.flatnonzero(energy > 0.1 * np.percentile(energy, 90))
    pitches = []
    for row in spectra[active]:
        inner = row[1:-1]
        peaks = np.flatnonzero((inner > row[:-2]) & (inner >= row[2:]) & (inner > max(row.max() / 30, 8 * np.median(row)))) + 1
        peaks = peaks[(frequencies[peaks] > 150) & (frequencies[peaks] < 2500)]
        if len(peaks) < 4:
            continue
        gaps = np.diff(frequencies[peaks])
        pitch = float(np.median(gaps))
        if 70 <= pitch <= 350 and np.mean(np.abs(gaps - pitch) < 0.15 * pitch) >= 0.6:
            pitches.append(pitch)
    # Speech melody: the pitch moves (a fixed comb is a test signal or a buzz).
    return len(pitches) >= 0.25 * max(len(active), 1) and float(np.std(pitches)) > 4.0
