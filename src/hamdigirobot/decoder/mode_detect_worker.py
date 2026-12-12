"""Qt thread shell around mode_detect.ModeDetector.

Runs on its own QThread: trial decoding takes seconds of CPU, which must not
stall the decoder thread that reads the audio.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal, Slot

from hamdigirobot.decoder.mode_detect import Detection, ModeDetector


class ModeDetectWorker(QObject):
    progress = Signal(int)  # seconds of audio heard so far
    finished = Signal(object, object)  # (this worker, mode_detect.Detection)

    def __init__(self, sample_rate: int, marker_hz: float, dial_hz: float | None = None) -> None:
        super().__init__()
        self._detector = ModeDetector(sample_rate, marker_hz, dial_hz)
        self._done = False
        self._seconds = -1

    def cancel(self) -> None:
        """Thread-safe."""
        self._detector.cancelled = True

    @Slot(object)
    def feed(self, samples) -> None:
        if self._done or self._detector.cancelled:
            return
        try:
            result = self._detector.feed(samples)
        except Exception:
            logging.getLogger(__name__).exception("mode detection failed")
            result = Detection(None, "internal error (see the log)")
        seconds = int(self._detector.seconds)
        if seconds != self._seconds:
            self._seconds = seconds
            self.progress.emit(seconds)
        if result is not None:
            self._done = True
            self.finished.emit(self, result)
