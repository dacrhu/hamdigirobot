"""The window's minimum size must follow the current mode only (a stale,
too tall one makes the window impossible to maximize)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from hamdigirobot.config import AppConfig
from hamdigirobot.modes import ALL_MODES
from hamdigirobot.ui.main_window import MainWindow


def test_size_floors_follow_the_mode_switch(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(AppConfig, "save", lambda *args, **kwargs: None)
    # No audio device or background update check in the test.
    monkeypatch.setattr(MainWindow, "_start_audio_pipeline", lambda *args: None)
    monkeypatch.setattr(MainWindow, "_start_update_check", lambda *args: None)
    app = QApplication.instance() or QApplication([])
    window = MainWindow(AppConfig())
    window.show()
    app.processEvents()
    try:
        for mode in [*ALL_MODES, ALL_MODES[0]]:
            window._mode = mode
            window._apply_mode_to_panels()
            floors = [p.minimumHeight() for p in (window.rx_panel, window.qso_panel, window.tx_panel)]
            app.processEvents()  # the layouts settle
            for panel, floor in zip((window.rx_panel, window.qso_panel, window.tx_panel), floors):
                if panel.isVisible():
                    panel.setMinimumHeight(0)
                    assert floor == panel.minimumSizeHint().height(), mode.key
                    panel.setMinimumHeight(floor)
    finally:
        window.close()
