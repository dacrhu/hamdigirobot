"""The once-a-second time stations: each test sends a frame as documented and
expects the time back."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from hamdigirobot.decoder.mode_detect import ModeDetector
from hamdigirobot.decoder.time_decoder import SWING, TimeDecoderCore
from hamdigirobot.decoder.timecodes import parse_bpc
from hamdigirobot.modes.time_signals import station_at

RATE = 8000
CET = timezone(timedelta(hours=1))
# The minute which the frames below announce or carry.
MINUTE, HOUR, DAY, MONTH, YEAR = 46, 23, 14, 12, 26
DAY_OF_YEAR = 348


def put(bits, first, value, weights):
    for i, weight in enumerate(weights):
        bits[first + i] = int(0 < weight <= value)
        value -= weight * bits[first + i]


def dcf_seconds():
    """Carrier-keyed tenths of each second of a DCF77 / ALS162 minute."""
    b = [0] * 59
    b[18] = b[20] = 1
    for first, value, weights in (
        (21, MINUTE, (1, 2, 4, 8, 10, 20, 40)),
        (29, HOUR, (1, 2, 4, 8, 10, 20)),
        (36, DAY, (1, 2, 4, 8, 10, 20)),
        (42, 1, (1, 2, 4)),
        (45, MONTH, (1, 2, 4, 8, 10)),
        (50, YEAR, (1, 2, 4, 8, 10, 20, 40, 80)),
    ):
        for i in reversed(range(len(weights))):
            b[first + i] = int(value >= weights[i])
            value -= weights[i] * b[first + i]
    for first, parity in ((21, 28), (29, 35), (36, 58)):
        b[parity] = sum(b[first:parity]) % 2
    return [[0] if not bit else [0, 1] for bit in b] + [[]]


def msf_seconds():
    a, b = [0] * 60, [0] * 60
    put(a, 17, YEAR, (80, 40, 20, 10, 8, 4, 2, 1))
    put(a, 25, MONTH, (10, 8, 4, 2, 1))
    put(a, 30, DAY, (20, 10, 8, 4, 2, 1))
    put(a, 36, 1, (4, 2, 1))
    put(a, 39, HOUR, (20, 10, 8, 4, 2, 1))
    put(a, 45, MINUTE, (40, 20, 10, 8, 4, 2, 1))
    a[52:60] = [0, 1, 1, 1, 1, 1, 1, 0]
    for first, last, parity in ((17, 24, 54), (25, 35, 55), (36, 38, 56), (39, 51, 57)):
        b[parity] = (sum(a[first : last + 1]) + 1) % 2
    keyed = [[0] + [1] * a[i] + [2] * b[i] for i in range(60)]
    keyed[0] = [0, 1, 2, 3, 4]
    return keyed


def marked_seconds(jjy):
    """WWVB and JJY: the frame carries its own start, a minute earlier."""
    b = [0] * 60
    put(b, 1, MINUTE - 1, (40, 20, 10, 0, 8, 4, 2, 1))
    put(b, 12, HOUR, (20, 10, 0, 8, 4, 2, 1))
    put(b, 22, DAY_OF_YEAR, (200, 100, 0, 80, 40, 20, 10, 0, 8, 4, 2, 1))
    if jjy:
        b[36], b[37] = sum(b[12:19]) % 2, sum(b[1:9]) % 2
        put(b, 41, YEAR, (80, 40, 20, 10, 8, 4, 2, 1))
    else:
        put(b, 45, YEAR, (80, 40, 20, 10, 0, 8, 4, 2, 1))
    kinds = ["M" if i in (0, 9, 19, 29, 39, 49, 59) else str(bit) for i, bit in enumerate(b)]
    if jjy:  # full power first, keyed from there to the end
        return [list(range({"0": 8, "1": 5, "M": 2}[k], 10)) for k in kinds]
    return [list(range({"0": 2, "1": 5, "M": 8}[k])) for k in kinds]


def bpc_frame(second):
    v = [0] * 20
    def pack(first, last, value):
        for i in range(last, first - 1, -1):
            v[i], value = value % 4, value // 4
    def parity(first, last):
        return sum(bin(x).count("1") for x in v[first : last + 1]) % 2
    v[1] = second // 20
    pack(3, 4, HOUR - 12)
    pack(5, 7, MINUTE)
    pack(8, 9, 1)
    v[10] = 2 + parity(1, 9)  # 2: afternoon
    pack(11, 13, DAY)
    pack(14, 15, MONTH)
    pack(16, 18, YEAR)
    v[19] = parity(11, 18)
    return [[]] + [list(range(x + 1)) for x in v[1:]]


def keyed_audio(seconds, tone=1500.0, depth=0.15, noise=0.05):
    level = np.ones(len(seconds) * RATE)
    for i, tenths in enumerate(seconds):
        for t in tenths:
            level[i * RATE + t * RATE // 10 : i * RATE + (t + 1) * RATE // 10] = depth
    x = level * np.sin(2 * np.pi * tone * np.arange(len(level)) / RATE)
    return (x + noise * np.random.default_rng(3).standard_normal(len(x))).astype(np.float32)


def phase_audio(seconds, tone=1500.0, noise=0.05):
    """ALS162: a swing in the tenths listed, and other data later in the second."""
    rng = np.random.default_rng(4)
    swing = np.interp(np.arange(RATE // 10) / (RATE // 10) * 10, np.arange(11), np.append(SWING, 0.0))
    phase = np.zeros(len(seconds) * RATE)
    for i, tenths in enumerate(seconds):
        for t in tenths:
            phase[i * RATE + t * RATE // 10 :][: len(swing)] = swing
        if tenths:
            for t in (4, 6):
                if rng.integers(2):
                    phase[i * RATE + t * RATE // 10 :][: len(swing)] = swing
    x = np.sin(2 * np.pi * tone * np.arange(len(phase)) / RATE + phase)
    return (x + noise * rng.standard_normal(len(x))).astype(np.float32)


def decode(code, audio, expected, center=1500.0):
    core = TimeDecoderCore(RATE, code, center, now=lambda: expected)
    return "".join(core.process_block(audio[i : i + 1000]).decoded_text for i in range(0, len(audio), 1000))


def minutes(seconds):
    """The end of one minute, a whole one, and the start of the next."""
    return seconds[-10:] + seconds + seconds[:5]


@pytest.mark.parametrize(
    "code, seconds, zone",
    [
        ("dcf77", dcf_seconds(), "CET"),
        ("msf", msf_seconds(), "UTC"),
        ("wwvb", marked_seconds(False), "UTC"),
        ("jjy", marked_seconds(True), "JST"),
    ],
)
def test_frame(code, seconds, zone):
    offset = {"CET": 1, "UTC": 0, "JST": 9}[zone]
    expected = datetime(2026, 12, 14, HOUR, MINUTE, tzinfo=timezone(timedelta(hours=offset)))
    text = decode(code, keyed_audio(minutes(seconds), tone=1520.0), expected)
    assert text.splitlines()[1:] == [f"2026-12-14 Mon 23:46:00 {zone}"]


def test_als162():
    expected = datetime(2026, 12, 14, HOUR, MINUTE, tzinfo=CET)
    text = decode("als162", phase_audio(minutes(dcf_seconds())), expected)
    assert text.splitlines()[1:] == ["2026-12-14 Mon 23:46:00 CET"]


def test_bpc_needs_two_frames_which_agree():
    china = timezone(timedelta(hours=8))
    seconds = bpc_frame(0) + bpc_frame(20) + bpc_frame(40)[:3]
    text = decode("bpc", keyed_audio(seconds), datetime(2026, 12, 14, HOUR, MINUTE, 40, tzinfo=china))
    assert text.splitlines()[1:] == ["2026-12-14 Mon 23:46:40 CST"]
    assert parse_bpc("-" + "0" * 19 + "-") is None


def test_noise_prints_nothing():
    noise = np.random.default_rng(5).standard_normal(150 * RATE).astype(np.float32)
    for code in ("dcf77", "als162"):
        assert decode(code, noise, datetime.now(timezone.utc)) == ""


def detect(audio, dial_hz=None):
    detector = ModeDetector(RATE, 1500, dial_hz)
    for i in range(0, len(audio), 1000):
        result = detector.feed(audio[i : i + 1000])
        if result is not None:
            return result


@pytest.mark.parametrize(
    "audio, dial_hz, station",
    [
        (keyed_audio(dcf_seconds()[20:35]), None, "dcf77"),
        (keyed_audio(msf_seconds()[17:32]), 58500.0, "msf"),
        (keyed_audio(marked_seconds(False)[:15]), None, "wwvb"),
        (keyed_audio(marked_seconds(True)[:15]), 38500.0, "jjy40"),
        (phase_audio(dcf_seconds()[20:35]), None, "als162"),
    ],
)
def test_mode_detection(audio, dial_hz, station):
    result = detect(audio, dial_hz)
    assert (result.mode, result.station) == ("timesig", station)


def test_morse_is_not_a_time_signal():
    # "PARIS " at 20 wpm: keyed all the time, but not once a second.
    paris = "10111011101000101110001011101000101000101010000000"
    level = np.repeat([int(c) for c in paris * 6], int(0.06 * RATE))
    x = (level * np.sin(2 * np.pi * 1500 * np.arange(len(level)) / RATE)).astype(np.float32)
    assert detect(x + 0.02 * np.random.default_rng(6).standard_normal(len(x)).astype(np.float32)).mode != "timesig"


def test_shared_frequency():
    assert station_at(58500.0, 1500, "wwvb").key == "wwvb"
    assert station_at(58500.0, 1500).key == "msf"
