"""Mode auto detection on synthetic signals."""

import numpy as np
import pytest

from hamdigirobot.decoder.mode_detect import ModeDetector
from hamdigirobot.modes.baudot import encode_text
from hamdigirobot.tx.bpsk_modulator import BpskParams, synthesize as synthesize_psk
from hamdigirobot.tx.mfsk_modulator import MfskParams, synthesize as synthesize_mfsk
from hamdigirobot.tx.rtty_modulator import RttyParams, synthesize as synthesize_rtty
from tests.synth import (
    generate_morse_audio,
    synthesize_ardop,
    synthesize_serial_modem,
    synthesize_sitor_b,
    synthesize_wefax,
)

SAMPLE_RATE = 48_000
TEXT = "CQ CQ CQ DE HG7WHD HG7WHD PSE K. THE QUICK BROWN FOX 599 73 "


def _detect(wave, marker_hz, snr_db=0.0, seconds=40, dial_hz=None):
    length = seconds * SAMPLE_RATE
    audio = np.tile(wave, length // len(wave) + 1)[:length].astype(np.float32)
    sigma = 10 ** (-snr_db / 20) * np.sqrt(0.32)
    audio += np.random.default_rng(1).normal(0, sigma, length).astype(np.float32)
    detector = ModeDetector(SAMPLE_RATE, marker_hz, dial_hz)
    for start in range(0, length, 2400):
        result = detector.feed(audio[start : start + 2400])
        if result is not None:
            return result
    pytest.fail("no verdict")


@pytest.mark.parametrize("wpm", [12, 25, 40])
def test_cw(wpm):
    result = _detect(generate_morse_audio(TEXT, wpm, 700, SAMPLE_RATE), 650)
    assert result.mode == "cw" and abs(result.pitch_hz - 700) <= 5


def _keyed(durations, pitch=700.0):
    """A carrier switched on and off; `durations` alternate mark, gap (s)."""
    parts = [np.full(int(d * SAMPLE_RATE), 1.0 - i % 2) for i, d in enumerate(durations)]
    key = np.convolve(np.concatenate(parts), np.ones(240) / 240, mode="same")  # soft edges
    return 0.8 * key * np.sin(2 * np.pi * pitch * np.arange(len(key)) / SAMPLE_RATE)


def test_hand_keyed_cw_with_uneven_timing():
    rng = np.random.default_rng(5)
    dot = 0.07
    durations = []
    for _ in range(120):
        durations += [dot * rng.choice([1, 3]), dot * rng.choice([1, 3, 7], p=[0.7, 0.22, 0.08])]
    uneven = np.array(durations) * rng.uniform(0.85, 1.15, len(durations))
    assert _detect(_keyed(uneven), 700).mode == "cw"


def test_irregular_keying_is_not_cw():
    """A pulsed interferer or one tone of an FSK signal."""
    rng = np.random.default_rng(5)
    assert _detect(_keyed(rng.uniform(0.02, 0.5, 300)), 700).mode != "cw"


@pytest.mark.parametrize("key,baud", [("psk31", 31.25), ("bpsk63", 62.5)])
@pytest.mark.parametrize("text", [TEXT, " "])  # " ": nearly only idle reversals
def test_psk(key, baud, text):
    result = _detect(synthesize_psk(text, BpskParams(1100, baud)).samples, 1140)
    assert result.mode == key and abs(result.pitch_hz - 1100) <= 5


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("snr_db", [0.0, 15.0])
def test_sitor_b(reverse, snr_db):
    wave = synthesize_sitor_b(TEXT, 1700, SAMPLE_RATE, reverse=reverse)
    result = _detect(wave, 1710, snr_db)
    assert result.mode == "sitorb" and abs(result.pitch_hz - 1700) <= 8


@pytest.mark.parametrize("shift", [170, 425, 850])
def test_rtty(shift):
    wave = synthesize_rtty(encode_text(TEXT), RttyParams(mark_hz=1300, shift_hz=shift)).samples
    result = _detect(wave, 1300 + shift / 2)
    assert (result.mode, result.shift_hz) == ("rtty", shift)
    assert abs(result.pitch_hz - 1300) <= 5


@pytest.mark.parametrize("baud,stop_bits", [(45.45, 1.0), (45.45, 2.0), (50.0, 1.5), (75.0, 1.5)])
def test_rtty_speeds(baud, stop_bits):
    params = RttyParams(baud=baud, mark_hz=1300, stop_bits=stop_bits)
    wave = synthesize_rtty(encode_text(TEXT), params).samples
    assert _detect(wave, 1385).mode == "rtty"


def test_rtty_with_pauses_between_transmissions():
    """Short exchanges with receiver noise in between, as in a contest."""
    over = synthesize_rtty(encode_text("CQ TEST DE HG7WHD"), RttyParams(mark_hz=1300)).samples
    wave = np.concatenate([over, np.zeros(2 * SAMPLE_RATE)])
    assert _detect(wave, 1385, snr_db=10.0).mode == "rtty"


def test_rtty_which_starts_late_is_found_while_trial_decoding():
    over = synthesize_rtty(encode_text(TEXT), RttyParams(mark_hz=1300)).samples[: 30 * SAMPLE_RATE]
    # A wide-band burst of other FSK fills the first look.
    other = _fsk(2, 100.0, 425, base_hz=1300.0, count=600)
    result = _detect(np.concatenate([other, over]), 1385, snr_db=10.0)
    assert result.mode == "rtty"


@pytest.mark.parametrize("baud,shift", [(50.0, 170), (100.0, 170), (100.0, 425), (200.0, 200)])
def test_other_fsk_is_not_rtty(baud, shift):
    """SITOR, ARQ, PACTOR...: two alternating tones without Baudot frames."""
    wave = _fsk(2, baud, shift, base_hz=1300.0, count=int(12 * baud))
    assert _detect(wave, 1300 + shift / 2).mode != "rtty"


@pytest.mark.parametrize("contestia,tones,bandwidth", [(False, 8, 250), (True, 16, 500), (False, 32, 1000)])
def test_olivia_contestia(contestia, tones, bandwidth):
    params = MfskParams(1530.0, tones, bandwidth, contestia)
    result = _detect(synthesize_mfsk(TEXT, params).samples, 1500)
    assert result.mode == ("contestia" if contestia else "olivia")
    assert (result.tones, result.bandwidth_hz) == (tones, bandwidth)
    assert abs(result.pitch_hz - 1530) <= 5


@pytest.mark.parametrize("wave", [np.zeros(SAMPLE_RATE), 0.5 * np.sin(2 * np.pi * 1000 * np.arange(SAMPLE_RATE) / SAMPLE_RATE)])
def test_noise_and_plain_carrier_are_not_recognised(wave):
    assert _detect(wave, 1000).mode is None


def _fsk(tones, baud, spacing, base_hz=1000.0, count=200, seed=3):
    """Smoothed random M-FSK, like FT8 / FT4 (not their real coding)."""
    per = int(round(SAMPLE_RATE / baud))
    symbols = np.random.default_rng(seed).integers(0, tones, count)
    frequency = np.repeat(base_hz + spacing * symbols, per)
    smooth = per // 4
    frequency = np.convolve(frequency, np.ones(smooth) / smooth, mode="same")
    return 0.8 * np.sin(2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE)


def _sstv(line_s, lines=40):
    """A 5 ms 1200 Hz sync pulse per line, then a 1500..2300 Hz ramp."""
    sync = np.full(int(0.005 * SAMPLE_RATE), 1200.0)
    picture = np.linspace(1500.0, 2300.0, int(line_s * SAMPLE_RATE) - len(sync))
    frequency = np.tile(np.concatenate([sync, picture]), lines)
    return 0.8 * np.sin(2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE)


def _voice(seconds=8):
    """Harmonics of a wandering pitch, in syllables."""
    t = np.arange(seconds * SAMPLE_RATE) / SAMPLE_RATE
    pitch = 130 + 35 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(pitch) / SAMPLE_RATE
    wave = sum(np.sin(k * phase) / np.sqrt(k) for k in range(2, 16))
    return 0.3 * wave * (0.55 + 0.45 * np.sin(2 * np.pi * 3 * t))


@pytest.mark.parametrize("name,wave", [("FT8", _fsk(8, 6.25, 6.25)), ("FT4", _fsk(4, 20.833, 20.833))])
def test_ft8_and_ft4_are_named(name, wave):
    result = _detect(wave, 1030)
    assert (result.mode, result.other) == (None, name)


@pytest.mark.parametrize("line_s", [0.150, 0.4464])
def test_sstv_is_named(line_s):
    result = _detect(_sstv(line_s), 1700)
    assert (result.mode, result.other) == (None, "SSTV")


def test_voice_is_named():
    result = _detect(_voice(), 600)
    assert (result.mode, result.other) == (None, "Voice (SSB)")


@pytest.mark.parametrize("carrier", [1200.0, 1800.0])
def test_stanag4285_is_named(carrier):
    wave = synthesize_serial_modem(10, SAMPLE_RATE, carrier_hz=carrier)
    result = _detect(wave, carrier, snr_db=5.0)
    assert (result.mode, result.other) == (None, "probably STANAG 4285")


@pytest.mark.parametrize("frame_symbols", [0, 480])  # no frame; 200 ms
def test_other_serial_modem_is_not_stanag4285(frame_symbols):
    wave = synthesize_serial_modem(10, SAMPLE_RATE, frame_symbols=frame_symbols)
    assert "4285" not in _detect(wave, 1800, snr_db=5.0).other


def test_short_period_is_not_stanag4285():
    """Repeats every 106.67 ms only because it repeats every 13.33 ms."""
    t = np.arange(SAMPLE_RATE * 16 // 10) / SAMPLE_RATE  # 15 frames
    rng = np.random.default_rng(3)
    wave = sum(np.sin(2 * np.pi * f * t + rng.uniform(0, 6.3)) for f in range(600, 3000, 75))
    wave = 0.8 * wave / np.abs(wave).max()
    assert "4285" not in _detect(wave, 1800, snr_db=10.0).other


def test_carrier_is_named():
    wave = 0.5 * np.sin(2 * np.pi * 1000 * np.arange(SAMPLE_RATE) / SAMPLE_RATE)
    assert _detect(wave, 1000).other == "Unmodulated carrier"


def test_rig_frequency_decides_on_the_ft8_frequency():
    wave = synthesize_psk(TEXT, BpskParams(1100, 31.25)).samples
    assert _detect(wave, 1100, dial_hz=14_074_000).other == "FT8"
    assert _detect(wave, 1100, dial_hz=14_070_000).mode == "psk31"


def _chart(lines=80):
    """A weather chart: white, with a few thin black lines drifting across."""
    picture = np.ones((lines, 600))
    for start, slope in ((40, 1.3), (150, -0.4), (310, 0.7), (480, -1.1)):
        for n, line in enumerate(picture):
            column = int(start + slope * n) % 590
            line[column : column + 8] = 0.0
    return picture


@pytest.mark.parametrize("marker", [1500.0, 1900.0, 2300.0])
def test_wefax(marker):
    result = _detect(synthesize_wefax(_chart(), SAMPLE_RATE), marker, snr_db=10.0)
    assert result.mode == "wefax"
    assert abs(result.pitch_hz - 1900) <= 30


def test_mistuned_wefax_is_not_switched_to():
    """Black is below the passband: say so, and how far to tune."""
    wave = synthesize_wefax(_chart(), SAMPLE_RATE, center_hz=600.0)
    result = _detect(wave, 1000.0, snr_db=10.0)
    assert result.mode is None and result.other == "WEFAX, mistuned"
    assert "1.3 kHz lower" in result.message


def _binary_fsk(bits, baud, shift, mark=1240.0, rate=48_000):
    """Phase-continuous two-tone keying of `bits`."""
    index = (np.arange(int(len(bits) * rate / baud)) * baud / rate).astype(int)
    hz = mark + shift * np.asarray(bits)[index]
    return (0.5 * np.sin(2 * np.pi * np.cumsum(hz) / rate)).astype(np.float32)


@pytest.mark.parametrize("baud, shift", [(75.0, 200), (50.0, 450), (100.0, 850)])
def test_synchronous_fsk_is_named(baud, shift):
    bits = np.random.default_rng(5).integers(0, 2, int(40 * baud))
    result = _detect(_binary_fsk(bits, baud, shift), 1240 + shift / 2, snr_db=10.0)
    assert (result.mode, result.other) == (None, f"Synchronous FSK, {baud:g} Bd")


def test_50_baud_200_hz_synchronous_fsk_is_probably_cis_50_50():
    bits = np.random.default_rng(5).integers(0, 2, 2000)
    result = _detect(_binary_fsk(bits, 50.0, 200), 1340, snr_db=10.0)
    assert (result.mode, result.other) == (None, "Synchronous FSK, 50 Bd, probably CIS-50-50")


def test_synchronous_fsk_mixed_with_idle_reversals_is_named():
    # Like a real CIS-50-50 link: stretches of data between idling reversals,
    # which fit any framing and must not make it look like start / stop data.
    rng = np.random.default_rng(7)
    parts = []
    for _ in range(40):
        parts.append(rng.integers(0, 2, 100))
        parts.append(np.tile([0, 1], 35))
    result = _detect(_binary_fsk(np.concatenate(parts), 50.0, 200, mark=920.0), 1010, snr_db=10.0, seconds=60)
    assert (result.mode, result.other) == (None, "Synchronous FSK, 50 Bd, probably CIS-50-50")


def test_start_stop_fsk_is_not_called_synchronous():
    # 8-bit characters: not Baudot, but framed by a start and a stop bit.
    rng = np.random.default_rng(6)
    bits = [b for _ in range(int(40 * 75 / 10)) for b in (0, *rng.integers(0, 2, 8), 1)]
    result = _detect(_binary_fsk(bits, 75.0, 200), 1340, snr_db=10.0)
    assert not result.other.startswith("Synchronous")


def test_half_symbol_offset_bursts_are_not_given_double_speed():
    # Two stations taking turns, their 100 Bd clocks half a symbol apart: every
    # tone change fits a 200 Bd clock, but nothing lasts one 200 Bd symbol.
    rng = np.random.default_rng(7)
    halves = []
    for turn in range(100):
        halves += [0] * (turn % 2) + list(np.repeat(rng.integers(0, 2, 40), 2))
    result = _detect(_binary_fsk(halves, 200.0, 200), 1340, snr_db=10.0)
    assert result.other != "Synchronous FSK, 200 Bd"


@pytest.mark.parametrize("baud, shift", [(41.67, 200), (50.0, 450), (75.0, 850)])
def test_idling_fsk_is_named(baud, shift):
    bits = np.arange(int(40 * baud)) % 2
    result = _detect(_binary_fsk(bits, baud, shift), 1240 + shift / 2, snr_db=10.0)
    assert (result.mode, result.other) == (None, f"Idling FSK, {baud:.3g} Bd")


def test_random_fsk_is_not_called_idle():
    bits = np.random.default_rng(8).integers(0, 2, int(40 * 41.67))
    result = _detect(_binary_fsk(bits, 41.67, 200), 1340, snr_db=10.0)
    assert not result.other.startswith("Idling")


@pytest.mark.parametrize("center", [1430, 1500, 1540])
@pytest.mark.parametrize("snr_db", [0.0, 15.0])
def test_ardop_is_named(center, snr_db):
    result = _detect(synthesize_ardop(SAMPLE_RATE, center), 1500, snr_db)
    assert result.mode is None and result.other == "ARDOP"


@pytest.mark.parametrize(
    "shape",
    [
        {"leader": False},  # 4FSK bursts of something else
        {"data_symbols": 0},  # two tone bursts
    ],
)
def test_other_bursts_are_not_ardop(shape):
    wave = synthesize_ardop(SAMPLE_RATE, **shape)
    assert _detect(wave, 1500, snr_db=15.0).other != "ARDOP"


@pytest.mark.parametrize("low,high", [(300, 2500), (500, 1300)])
def test_filtered_noise_is_no_signal(low, high):
    """A receiver's filter leaves next to nothing outside its passband; that
    must not count as the noise floor."""
    noise = np.random.default_rng(2).normal(0, 0.3, 40 * SAMPLE_RATE)
    spectrum = np.fft.rfft(noise)
    f = np.fft.rfftfreq(len(noise), 1.0 / SAMPLE_RATE)
    spectrum[(f < low) | (f > high)] *= 1e-4
    wave = np.fft.irfft(spectrum, len(noise)).astype(np.float32)
    detector = ModeDetector(SAMPLE_RATE, 1000)
    result = None
    for start in range(0, len(wave), 4800):
        result = result or detector.feed(wave[start : start + 4800])
    assert result is not None and result.message == "no signal near the marker"
