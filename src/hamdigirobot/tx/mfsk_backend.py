"""Olivia / Contestia TX backend: the RTTY backend's machinery (render the
whole message, play it, optional CAT PTT) with the MFSK waveform."""

from __future__ import annotations

from hamdigirobot.tx.mfsk_modulator import MfskParams, synthesize
from hamdigirobot.tx.rtty_backend import RttyAudioTxBackend


class MfskAudioTxBackend(RttyAudioTxBackend):
    def __init__(self, params: MfskParams, **kwargs) -> None:
        super().__init__(params=params, **kwargs)  # type: ignore[arg-type]

    def _render(self, text: str):
        return synthesize(text, self.params, sample_rate=self.samplerate)  # type: ignore[arg-type]
