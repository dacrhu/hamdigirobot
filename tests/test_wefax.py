"""WEFAX receive, on synthetic signals."""

import numpy as np
import pytest

from hamdigirobot.decoder.wefax_decoder import WIDTH, WefaxDecoderCore
from tests.synth import synthesize_wefax

SAMPLE_RATE = 48_000
COLUMNS = 100  # of the synthetic picture


def _bar(first, last, background=1.0):
    """A line: `background`, with columns first..last in the other shade."""
    line = np.full(COLUMNS, background)
    line[first:last] = 1.0 - background
    return line


def _receive(audio, block=2400, **options):
    core = WefaxDecoderCore(SAMPLE_RATE, **options)
    events = []
    for i in range(0, len(audio), block):
        events += core.process_block(audio[i : i + block]).image or []
    return events


def _lines(events):
    return np.array([event[1] for event in events if event[0] == "line"])


def _dark_center(line):
    """Middle of the dark part, 0..1 of the line."""
    dark = np.flatnonzero(line < 128)
    return float(np.angle(np.exp(2j * np.pi * dark / WIDTH).mean()) / (2 * np.pi) % 1.0)


def _noisy(wave, snr_db, seed=1):
    sigma = 10 ** (-snr_db / 20) * np.sqrt(0.32)
    return (wave + np.random.default_rng(seed).normal(0, sigma, len(wave))).astype(np.float32)


@pytest.mark.parametrize("lpm", [60, 120])
def test_draws_the_lines(lpm):
    audio = synthesize_wefax(np.tile(_bar(20, 50), (20, 1)), SAMPLE_RATE, lpm=lpm)
    lines = _lines(_receive(_noisy(audio, 20), lpm=lpm))
    assert len(lines) >= 19 and lines.shape[1] == WIDTH
    picture = np.median(lines[2:], axis=0)
    assert np.all(picture[int(0.23 * WIDTH) : int(0.47 * WIDTH)] < 40)
    assert np.all(picture[int(0.55 * WIDTH) : int(0.95 * WIDTH)] > 215)
    assert _dark_center(picture) == pytest.approx(0.35, abs=0.01)


def test_tolerates_mistuning():
    """Off by 100 Hz the shades move, but black stays black."""
    audio = synthesize_wefax(np.tile(_bar(20, 50), (10, 1)), SAMPLE_RATE, center_hz=2000.0)
    picture = np.median(_lines(_receive(audio))[2:], axis=0)
    assert picture[int(0.35 * WIDTH)] < 80 and picture[int(0.8 * WIDTH)] > 215


def test_phasing_moves_the_left_edge():
    # Joined 0.3 line late: the pulse is found and moved to the edge.
    phasing = np.tile(_bar(0, 5, background=0.0), (20, 1))
    picture = np.tile(_bar(20, 50), (10, 1))
    audio = synthesize_wefax(np.vstack([phasing, picture]), SAMPLE_RATE)
    lines = _lines(_receive(_noisy(audio[int(0.15 * SAMPLE_RATE) :], 20)))
    # The pulse's middle is the edge, so the picture starts 0.025 later.
    assert _dark_center(lines[-3]) == pytest.approx(0.35 - 0.025, abs=0.01)


def test_manual_shift():
    audio = synthesize_wefax(np.tile(_bar(20, 50), (10, 1)), SAMPLE_RATE)
    core = WefaxDecoderCore(SAMPLE_RATE)
    core.shift_phase(0.25)
    lines = _lines(core.process_block(audio).image)
    assert _dark_center(lines[-2]) == pytest.approx(0.10, abs=0.01)


def test_slant_correction():
    """A transmitter 500 ppm slow, straightened by the same correction."""
    audio = synthesize_wefax(np.tile(_bar(20, 50), (120, 1)), SAMPLE_RATE, lpm=120 / 1.0005)
    slanted = _lines(_receive(audio))
    straight = _lines(_receive(audio, slant_ppm=500))
    assert _dark_center(slanted[-2]) - _dark_center(slanted[2]) == pytest.approx(0.058, abs=0.01)
    assert _dark_center(straight[-2]) == pytest.approx(_dark_center(straight[2]), abs=0.003)


def _tone(hz, seconds):
    t = np.arange(int(seconds * 8000)) / 8000
    line = (np.sin(2 * np.pi * hz * t + 0.1) > 0).astype(float).reshape(-1, 4000)
    return synthesize_wefax(line, SAMPLE_RATE)


def test_start_and_stop_tones():
    picture = synthesize_wefax(np.tile(_bar(20, 50), (10, 1)), SAMPLE_RATE)
    audio = np.concatenate([_tone(300, 5), picture, _tone(450, 5)])
    events = _receive(_noisy(audio, 15))
    assert [event[0] for event in events if event[0] != "line"] == ["start", "stop"]


def test_noise_is_neither_tone_nor_phasing():
    noise = np.random.default_rng(3).normal(0, 0.3, 60 * SAMPLE_RATE).astype(np.float32)
    events = _receive(noise)
    assert all(event[0] == "line" for event in events) and len(events) >= 118
