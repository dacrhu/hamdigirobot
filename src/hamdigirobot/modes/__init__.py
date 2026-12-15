"""Operating modes (adásmódok) HAM Digi Robot supports.

The UI layout is shared between modes; only the mode-specific controls
(speed vs. baud, pitch vs. mark tone, ...) and the TX/RX signal chains
differ. `ModeSpec` is the small, Qt-free registry entry the rest of the app
keys off (menu, window title, ADIF MODE field); the actual encoders and
decoders live next to the CW ones (tx/, decoder/) and are picked in
ui.main_window.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSpec:
    key: str  # value stored in config.AppConfig.mode
    label: str  # shown in the Mode menu / window title
    adif_mode: str  # ADIF MODE field value for QSO logging
    adif_submode: str = ""  # ADIF SUBMODE (e.g. PSK / BPSK63), "" = none
    can_transmit: bool = True  # False: a receive-only mode


CW = ModeSpec("cw", "CW", "CW")
RTTY = ModeSpec("rtty", "RTTY", "RTTY")
PSK31 = ModeSpec("psk31", "PSK31", "PSK", "PSK31")
BPSK63 = ModeSpec("bpsk63", "BPSK63", "PSK", "BPSK63")
# The Olivia submode ("OLIVIA 8/250") depends on the settings, see AppConfig.adif_submode.
OLIVIA = ModeSpec("olivia", "Olivia", "OLIVIA")
CONTESTIA = ModeSpec("contestia", "Contestia", "CONTESTI")  # ADIF's spelling
# Maritime safety broadcasts (NAVTEX) and other SITOR FEC traffic.
SITORB = ModeSpec("sitorb", "SITOR-B / NAVTEX", "TOR", "SITORB", can_transmit=False)
# HF weather charts and other radiofax pictures.
WEFAX = ModeSpec("wefax", "WEFAX", "FAX", can_transmit=False)
# Long wave data transmitters which send the time (see modes.time_signals).
TIMESIG = ModeSpec("timesig", "Time signal", "RTTY", can_transmit=False)

# A joke: the buzz of UVB-76 (4625 kHz USB), each one answered with a line.
BUZZER = ModeSpec("buzzer", "UVB-76 buzzer", "FAX", can_transmit=False)

PSK_BAUD = {PSK31.key: 31.25, BPSK63.key: 62.5}

ALL_MODES: list[ModeSpec] = [CW, RTTY, PSK31, BPSK63, OLIVIA, CONTESTIA, SITORB, WEFAX, TIMESIG, BUZZER]
_BY_KEY = {m.key: m for m in ALL_MODES}


def mode_by_key(key: str) -> ModeSpec:
    """Unknown/corrupt keys fall back to CW (the original mode)."""
    return _BY_KEY.get(key, CW)
