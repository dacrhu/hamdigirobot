"""Recognising signals HAM Digi Robot can't decode, so that mode detection can
at least name them. Only ones with a clear signature are attempted:

- FT8 / FT4: frequency shifting at their own symbol rate, constant power,
- SSTV: 1200 Hz sync pulses at a known line period,
- STANAG 4285: a wide signal which repeats every 106.67 ms,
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


# STANAG 4285 (serial HF modem, 2400 Bd): every 106.67 ms frame of 256 symbols
# starts with the same 80, and has the same 48 probe symbols in it.
STANAG4285_FRAME = 256 / 2400  # seconds
STANAG4285_MIN_REPEAT = 0.25  # correlation from frame to frame
# The frame's correlation against the best at any other lag from 5 ms on:
# short periods, other frames, and narrow signals (it dies away slowly).
STANAG4285_MIN_DOMINANCE = 1.5
# The same pattern is in every frame, so three frames on it can't be stronger
# (margin for noise). Other frames that 106.67 ms divides into are.
STANAG4285_LATER_MARGIN = 0.03


def mode_for_dial(dial_hz: float | None) -> str | None:
    """The mode the rig's frequency is reserved for, by convention."""
    if dial_hz is None:
        return None
    for name, frequencies in DIAL_KHZ.items():
        if any(abs(dial_hz - khz * 1000.0) <= DIAL_TOLERANCE_HZ for khz in frequencies):
            return name
    return None


# WEFAX at 120 lines per minute: the frequency repeats every half second (the
# lines of a chart change little from one to the next) and at no other lag
# nearby; most of a chart is one shade, with excursions to one side of it only.
FAX_LINE = RATE // 2  # samples
FAX_OTHER_LAGS = (0.61, 0.77, 0.89, 0.95, 1.05, 1.11, 1.23, 1.39)  # of a line
FAX_MIN_REPEAT = 0.4  # correlation from line to line
FAX_MIN_CONTRAST = 0.35  # ... minus the best at the other lags
FAX_MIN_MAIN_SHADE = 0.65  # share of the time within FAX_SHADE_HZ of one tone
FAX_SHADE_HZ = 100.0
FAX_EXCURSION_HZ = 300.0
FAX_MIN_EXCURSIONS = 0.02  # share of the time, to the other shade
FAX_ONE_SIDED = 0.25  # at most this much of them to the other side


def find_wefax(x: np.ndarray, peak_hz: float) -> tuple[float, bool] | None:
    """A weather chart whose strongest tone is at `peak_hz`: that tone's exact
    frequency and whether it is white (else black). None: no chart."""
    if len(x) < 4 * FAX_LINE:
        return None
    hz = _frequency(analytic_band(x, peak_hz, 900.0))
    # Median of 5: noise spikes.
    hz = np.median(np.lib.stride_tricks.sliding_window_view(np.clip(hz, -900.0, 900.0), 5), axis=1)
    counts, edges = np.histogram(hz, bins=90, range=(-900.0, 900.0))
    shade = float(edges[counts.argmax()] + 10.0)
    if np.mean(np.abs(hz - shade) < FAX_SHADE_HZ) < FAX_MIN_MAIN_SHADE:
        return None
    below, above = np.mean(hz < shade - FAX_EXCURSION_HZ), np.mean(hz > shade + FAX_EXCURSION_HZ)
    if max(below, above) < FAX_MIN_EXCURSIONS or min(below, above) > FAX_ONE_SIDED * max(below, above):
        return None
    v = hz - hz.mean()

    def repeat(lag: int) -> float:
        a, b = v[:-lag], v[lag:]
        return float(a @ b / (np.sqrt((a @ a) * (b @ b)) + 1e-12))

    # A few samples either way: the sound card's clock.
    on = max(repeat(FAX_LINE + d) for d in range(-4, 5))
    off = max(repeat(int(FAX_LINE * k)) for k in FAX_OTHER_LAGS)
    if on < FAX_MIN_REPEAT or on - off < FAX_MIN_CONTRAST:
        return None
    main = hz[np.abs(hz - shade) < FAX_SHADE_HZ]
    return peak_hz + float(np.median(main)), bool(below > above)


def is_stanag4285(x: np.ndarray) -> bool:
    """A wide signal with STANAG 4285's frame period."""
    lag = round(STANAG4285_FRAME * RATE)
    if len(x) < 8 * lag:
        return False
    # The analytic signal of the SSB passband: its correlation is an envelope,
    # whatever the carrier's frequency.
    z = analytic_band(x, 1800.0, 1600.0)
    spectrum = np.fft.fft(z, 2 * len(z))
    correlation = np.abs(np.fft.ifft(np.abs(spectrum) ** 2)[: 4 * lag])
    # Normalised, allowing for the shorter overlap at longer lags.
    r = correlation / (correlation[0] + 1e-12) * len(z) / (len(z) - np.arange(4 * lag))
    # A sample either way: the frame is not a whole number of samples.
    on, later = (float(r[d - 1 : d + 2].max()) for d in (lag, 3 * lag))
    other = max(r[int(0.005 * RATE) : lag - 12].max(), r[lag + 12 : lag + 100].max())
    return bool(
        on >= STANAG4285_MIN_REPEAT
        and on >= STANAG4285_MIN_DOMINANCE * other
        and on >= later - STANAG4285_LATER_MARGIN
    )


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
