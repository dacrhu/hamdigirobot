"""Olivia / Contestia and PSK31: loopback through synthetic audio."""

import numpy as np
import pytest

from hamdigirobot.config import AppConfig
from hamdigirobot.decoder.bpsk_decoder import BpskDecoderCore
from hamdigirobot.decoder.mfsk_decoder import MfskDecoderCore
from hamdigirobot.modes import mfsk_code
from hamdigirobot.tx.bpsk_modulator import synthesize as synthesize_psk
from hamdigirobot.tx.mfsk_modulator import MfskParams, center_range, synthesize

SAMPLE_RATE = 48_000
TEXT = "CQ CQ DE HG7WHD K\nRST 599 73"


def _run(core, audio):
    return "".join(core.process_block(audio[i : i + 2400]).decoded_text for i in range(0, len(audio), 2400))


def _audio(wave, tail_s, snr_db=None, seed=1):
    audio = np.concatenate([np.zeros(SAMPLE_RATE), wave, np.zeros(int(SAMPLE_RATE * tail_s))]).astype(np.float32)
    if snr_db is not None:
        sigma = 10 ** (-snr_db / 20) * np.sqrt(0.32)
        audio += np.random.default_rng(seed).normal(0, sigma, len(audio)).astype(np.float32)
    return audio


def _loopback(tx, rx=None, snr_db=None, text=TEXT):
    block_s = mfsk_code.code_spec(tx.contestia).block_len / tx.spacing_hz
    audio = _audio(synthesize(text, tx).samples, 5 * block_s, snr_db)
    return _run(MfskDecoderCore(SAMPLE_RATE, rx or tx), audio)


@pytest.mark.parametrize("contestia", [False, True])
@pytest.mark.parametrize("tones,bandwidth", [(4, 250), (8, 250), (16, 500), (32, 1000), (64, 2000)])
def test_loopback(contestia, tones, bandwidth):
    assert _loopback(MfskParams(1500.0, tones, bandwidth, contestia)) == TEXT


@pytest.mark.parametrize("contestia", [False, True])
def test_loopback_below_the_noise(contestia):
    # -10 dB signal to noise over the 24 kHz audio band.
    assert _loopback(MfskParams(1500.0, 16, 500, contestia), snr_db=-10.0) == TEXT


def test_loopback_with_mistuning():
    rx = MfskParams(1500.0, 8, 250)
    tx = MfskParams(1550.0, 8, 250)  # within +-4 tone spacings
    assert _loopback(tx, rx) == TEXT


@pytest.mark.parametrize("contestia", [False, True])
def test_noise_only_stays_squelched(contestia):
    noise = np.random.default_rng(5).normal(0, 0.1, SAMPLE_RATE * 40).astype(np.float32)
    core = MfskDecoderCore(SAMPLE_RATE, MfskParams(1500.0, 8, 250, contestia))
    assert _run(core, noise) == ""
    assert not core.squelch_open


def test_params_change_takes_effect():
    core = MfskDecoderCore(SAMPLE_RATE, MfskParams(1500.0, 32, 1000))
    new = MfskParams(1200.0, 8, 500, True)
    core.set_params(new)
    block_s = 32 / new.spacing_hz
    assert _run(core, _audio(synthesize("CQ", new).samples, 5 * block_s)) == "CQ"
    assert core.effective_bandwidth_hz == 500


def test_block_code_roundtrip():
    # Contestia upper-cases and has no lower case; unsendable characters are skipped.
    assert [c for c, _ in mfsk_code.encode_text("a é", True)] == [33, 59]
    assert [c for c, _ in mfsk_code.encode_text("a é", False)] == [97, 32]
    for contestia in (False, True):
        spec = mfsk_code.code_spec(contestia)
        symbols = mfsk_code.encode_block([1, 2, 3], spec, 3)
        assert len(symbols) == spec.block_len and symbols.max() < 8


def test_center_keeps_the_band_in_the_audio_range():
    for bandwidth in mfsk_code.BANDWIDTH_CHOICES:
        low, high = center_range(bandwidth)
        assert low - bandwidth / 2 >= 0 and high + bandwidth / 2 <= 3500 and low < high


def test_config_params_and_adif_submode():
    config = AppConfig(mode="olivia", olivia_tones=8, olivia_bandwidth_hz=250)
    assert config.adif_submode() == "OLIVIA 8/250"
    assert config.mfsk_params() == MfskParams(1500.0, 8, 250, False)
    assert AppConfig(mode="contestia", contestia_tones=7).mfsk_params().tones == 8
    assert AppConfig(mode="psk31").adif_submode() == "PSK31"
    assert AppConfig(mode="psk31").bpsk_params().baud == 31.25
    assert AppConfig(mode="bpsk63").bpsk_params().baud == 62.5


def test_psk31_loopback():
    params = AppConfig(mode="psk31").bpsk_params()
    audio = _audio(synthesize_psk(TEXT, params).samples, 2.0, snr_db=0.0)
    core = BpskDecoderCore(SAMPLE_RATE, carrier_hz=params.freq_hz, baud=params.baud)
    assert _run(core, audio).strip() == TEXT
    assert core.effective_bandwidth_hz == 62.5


def test_backend_renders_mfsk_waveform():
    from hamdigirobot.tx.mfsk_backend import MfskAudioTxBackend

    backend = MfskAudioTxBackend(params=MfskParams())
    wave = backend._render("CQ")
    assert wave is not None and [i for _, i in wave.char_starts] == [0, 1]
    assert np.max(np.abs(wave.samples)) <= 0.8001
    assert backend._render("é") is None


def test_tx_text_keeps_lower_case_only_where_the_mode_has_it():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from hamdigirobot.ui.tx_panel import TxPanel

    app = QApplication.instance() or QApplication([])  # noqa: F841
    panel = TxPanel(AppConfig())
    panel.set_uppercase(False)
    panel.tx_text_edit.setPlainText("Hello de HG7WHD")
    assert panel.tx_text_edit.toPlainText() == "Hello de HG7WHD"
    panel.set_uppercase(True)
    assert panel.tx_text_edit.toPlainText() == "HELLO DE HG7WHD"


@pytest.mark.parametrize("contestia", [False, True])
def test_fast_reception_delivers_sooner(contestia):
    params = MfskParams(1500.0, 8, 250, contestia)
    block_s = mfsk_code.code_spec(contestia).block_len / params.spacing_hz
    wave = synthesize(TEXT, params).samples

    def seconds_to_first_text(fast):
        audio = _audio(wave, 5 * block_s, snr_db=0.0)
        core = MfskDecoderCore(SAMPLE_RATE, params, fast=fast)
        out, first = "", None
        for i in range(0, len(audio), 2400):
            out += core.process_block(audio[i : i + 2400]).decoded_text
            if out and first is None:
                first = i / SAMPLE_RATE
        assert out == TEXT
        return first

    assert seconds_to_first_text(False) - seconds_to_first_text(True) == pytest.approx(2 * block_s, abs=0.5)


def test_fast_can_be_switched_while_running():
    params = MfskParams(1500.0, 8, 250)
    core = MfskDecoderCore(SAMPLE_RATE, params)
    core.set_fast(True)
    assert _run(core, _audio(synthesize("CQ", params).samples, 6.0)) == "CQ"
