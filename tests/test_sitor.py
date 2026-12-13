"""SITOR-B / NAVTEX receive, on synthetic signals."""

import numpy as np
import pytest

from hamdigirobot.decoder.sitor_decoder import SitorDecoderCore
from hamdigirobot.modes.ccir476 import Ccir476Decoder, encode_text
from tests.synth import synthesize_sitor_b

SAMPLE_RATE = 48_000
TEXT = "ZCZC EA01\nGALE WARNING 12: NW 7-8, VIS (POOR)/MODERATE.\nNNNN\n"


def _receive(audio, center_hz=1700.0, block=2400):
    core = SitorDecoderCore(SAMPLE_RATE, center_hz)
    return "".join(core.process_block(audio[i : i + block]).decoded_text for i in range(0, len(audio), block))


def _noisy(wave, snr_db, seed=1):
    sigma = 10 ** (-snr_db / 20) * np.sqrt(0.32)
    return (wave + np.random.default_rng(seed).normal(0, sigma, len(wave))).astype(np.float32)


def test_code_has_four_of_seven_and_round_trips():
    codes = encode_text(TEXT)
    assert all(bin(code).count("1") == 4 for code in codes)
    decoder = Ccir476Decoder()
    assert "".join(decoder.feed(code) for code in codes) == TEXT


@pytest.mark.parametrize("tuning_error", [-30, 0, 30])
@pytest.mark.parametrize("reverse", [False, True])
def test_decodes(reverse, tuning_error):
    wave = synthesize_sitor_b(TEXT, 1700 + tuning_error, SAMPLE_RATE, reverse=reverse)
    assert _receive(_noisy(wave, 10)) == TEXT


def test_decodes_in_noise():
    wave = synthesize_sitor_b(TEXT, 1700, SAMPLE_RATE)
    assert _receive(_noisy(wave, -6)) == TEXT


def test_the_second_copy_repairs_a_fade():
    """A gap shorter than the four characters between the two copies."""
    wave = synthesize_sitor_b(TEXT, 1700, SAMPLE_RATE).copy()
    start = int(4.0 * SAMPLE_RATE)
    wave[start : start + int(0.2 * SAMPLE_RATE)] = 0.0
    assert _receive(_noisy(wave, 15)) == TEXT


def test_prints_nothing_from_noise():
    noise = np.random.default_rng(3).normal(0, 0.3, 120 * SAMPLE_RATE).astype(np.float32)
    assert _receive(noise) == ""


def test_stops_after_the_transmission():
    wave = synthesize_sitor_b(TEXT, 1700, SAMPLE_RATE)
    audio = _noisy(np.concatenate([wave, np.zeros(20 * SAMPLE_RATE)]), 10)
    text = _receive(audio)
    assert text.startswith(TEXT) and len(text) - len(TEXT) <= 8
