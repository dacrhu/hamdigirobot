import random
from datetime import datetime, timezone

import numpy as np
from scipy.signal import butter, sosfilt

from hamdigirobot.decoder.buzzer_decoder import JOKES, BuzzerDecoderCore

RATE = 48000
NOW = datetime(2026, 12, 15, 20, 30, 0, tzinfo=timezone.utc)


def buzz_train(seconds, on=1.0, period=3.0, pulse_hz=109.0, noise=0.05, seed=1):
    """Pulses 109 times a second through a voice-band filter, on for `on` s of
    every `period` s, in noise."""
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    pulses = np.zeros(n)
    pulses[:: int(round(RATE / pulse_hz))] = 1.0
    sos = butter(2, [400, 2200], "bandpass", fs=RATE, output="sos")
    x = sosfilt(sos, pulses) * 3 * ((t % period) < on)
    return (x + noise * np.random.default_rng(seed).standard_normal(n)).astype(np.float32)


def run(audio, **kwargs):
    core = BuzzerDecoderCore(RATE, now=lambda: NOW, **kwargs)
    return "".join(core.process_block(audio[i : i + 4800]).decoded_text for i in range(0, len(audio), 4800))


def test_one_line_per_buzz():
    text = run(buzz_train(30)).splitlines()
    assert len(text) == 10
    assert text[0].startswith("20:30:00 UTC  BZZZT #1  ")
    assert text[-1].startswith("20:30:00 UTC  BZZZT #10  ")


def test_a_weak_buzz_is_heard():
    assert len(run(buzz_train(30, noise=0.15)).splitlines()) >= 8


def test_noise_is_not_a_buzz():
    noise = np.random.default_rng(2).normal(0, 0.05, 60 * RATE).astype(np.float32)
    assert run(noise) == ""


def test_speech_like_wobbling_pitch_is_not_a_buzz():
    t = np.arange(60 * RATE) / RATE
    phase = 2 * np.pi * np.cumsum(120 + 30 * np.sin(2 * np.pi * 0.4 * t)) / RATE
    voice = sum(np.sin(h * phase) / h for h in range(1, 15)) * 0.05 * (np.sin(2 * np.pi * 0.7 * t) > 0)
    assert run(voice.astype(np.float32)) == ""


def test_a_tone_is_not_a_buzz():
    t = np.arange(20 * RATE) / RATE
    assert run((0.2 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)) == ""


def test_jokes_do_not_repeat_until_all_are_used():
    core = BuzzerDecoderCore(RATE, rng=random.Random(3))
    seen = [core._joke() for _ in JOKES]
    assert sorted(seen) == sorted(JOKES)
    assert core._joke() in JOKES


def test_squelch_follows_the_buzz():
    core = BuzzerDecoderCore(RATE, now=lambda: NOW)
    audio = buzz_train(3, on=3.0)
    states = [core.process_block(audio[i : i + 4800]).squelch_open for i in range(0, len(audio), 4800)]
    assert states[0] is False and states[-1] is True
