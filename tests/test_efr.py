from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from hamdigirobot.decoder.efr_decoder import EfrDecoderCore, parse_time
from hamdigirobot.decoder.mode_detect import ModeDetector
from hamdigirobot.modes.time_signals import STATIONS, station_at, station_by_key

RATE = 8000
# A time telegram's user data as received from HGA22.
TIME = bytes.fromhex("77000000303a162e0c1a")
CET = timezone(timedelta(hours=1))
SENT = datetime(2026, 12, 14, 22, 58, 12, tzinfo=CET)


def modulate(users, center=1500.0, reverse=False, noise=0.0, gap=0.3):
    bits = [1] * 100
    for user in users:
        n = len(user)
        for byte in bytes([0x68, n, n, 0x68]) + user + bytes([sum(user) & 0xFF, 0x16]):
            data = [byte >> i & 1 for i in range(8)]
            bits += [0, *data, sum(data) % 2, 1]
        bits += [1] * int(gap * 200)
    level = np.repeat(np.array(bits), RATE // 200)
    hz = center + np.where((level == 1) != reverse, -170.0, 170.0)
    x = np.sin(2 * np.pi * np.cumsum(hz) / RATE)
    return (x + noise * np.random.default_rng(1).standard_normal(len(x))).astype(np.float32)


def decode(audio, now=SENT, **kwargs):
    core = EfrDecoderCore(RATE, now=lambda: now, **kwargs)
    return "".join(core.process_block(audio[i : i + 1000]).decoded_text for i in range(0, len(audio), 1000))


def test_parse_time():
    assert parse_time(TIME) == SENT
    assert parse_time(TIME[:-1]) is None
    assert parse_time(TIME[:5] + bytes([0xBA]) + TIME[6:]) is None  # marked invalid


@pytest.mark.parametrize("reverse", [False, True])
def test_time_and_switching_telegrams(reverse):
    other = bytes.fromhex("02200f") + bytes(range(22))
    audio = modulate([TIME, other], reverse=reverse)
    assert decode(audio).splitlines() == ["2026-12-14 Mon 22:58:12 CET"]
    text = decode(audio, show_other=True)
    assert text.splitlines() == [
        "2026-12-14 Mon 22:58:12 CET",
        "  telegram  02 20 0F : " + bytes(range(22)).hex(" ").upper(),
    ]


def test_clock_difference_is_reported():
    assert "differs by +60 s" in decode(modulate([TIME]), now=SENT + timedelta(minutes=1))


def test_noisy_signal():
    text = decode(modulate([TIME] * 5, noise=0.8))
    assert text.count("22:58:12") >= 4


def test_noise_alone_prints_nothing():
    noise = np.random.default_rng(2).standard_normal(60 * RATE).astype(np.float32)
    assert decode(noise) == ""


def test_stations():
    assert station_by_key("hga22").dial_khz(1500) == pytest.approx(134.1)
    assert station_by_key("nonsense") is STATIONS[0]

def detect(audio, marker, dial_hz=None):
    detector = ModeDetector(RATE, marker, dial_hz)
    for i in range(0, len(audio), 1000):
        result = detector.feed(audio[i : i + 1000])
        if result is not None:
            return result


@pytest.mark.parametrize("marker, reverse", [(1500, False), (1330, False), (1670, True)])
def test_mode_detection(marker, reverse):
    # Mostly idle, as on the air: a telegram every few seconds.
    audio = modulate([TIME] * 3, gap=3.0, reverse=reverse, noise=0.3)
    result = detect(audio, marker, dial_hz=134100.0)
    assert (result.mode, result.station) == ("timesig", "hga22")
    assert result.pitch_hz == pytest.approx(1500, abs=5)


def test_station_at():
    assert station_at(137100.0, 1500).key == "hga22"  # LSB
    assert station_at(127600.0, 1500).key == "dcf49"
    assert station_at(7040000.0, 1500) is None
