"""The received WEFAX picture: a roll of scan lines which grows downwards, one
transmission after the other."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QWidget

from hamdigirobot.decoder.wefax_decoder import WIDTH

MAX_LINES = 4800  # 40 minutes at 120 lpm; older lines scroll out
SEPARATOR_LINES = 12
SEPARATOR_LEVEL = 128


class FaxImage(QWidget):
    #: The operator clicked here (0..1 across): that is where lines start.
    clicked = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lines = np.zeros((MAX_LINES, WIDTH), dtype=np.uint8)
        self._slants = np.zeros(MAX_LINES)  # ppm each line was received with
        self._count = 0
        self._slant_ppm = 0.0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.CrossCursor)

    @property
    def line_count(self) -> int:
        return self._count

    def set_slant(self, ppm: float) -> None:
        self._slant_ppm = ppm
        self.update()

    def add_line(self, line: np.ndarray) -> None:
        if self._count == MAX_LINES:
            drop = MAX_LINES // 8
            self._lines[:-drop] = self._lines[drop:]
            self._slants[:-drop] = self._slants[drop:]
            self._count -= drop
        self._lines[self._count] = line
        self._slants[self._count] = self._slant_ppm
        self._count += 1
        self._fit_height()

    def add_separator(self) -> None:
        for _ in range(SEPARATOR_LINES):
            self.add_line(np.full(WIDTH, SEPARATOR_LEVEL, dtype=np.uint8))

    def clear(self) -> None:
        self._count = 0
        self._fit_height()

    def shift_left(self, fraction: float) -> None:
        self._lines[: self._count] = np.roll(self._lines[: self._count], -round(fraction * WIDTH), axis=1)
        self.update()

    def image(self) -> QImage:
        """The picture as received, with the slant correction applied."""
        lines = self._lines[: self._count]
        # A changed slant moves the older lines, the newest stays put.
        behind = np.arange(self._count) - (self._count - 1)
        shifts = np.round(behind * (self._slant_ppm - self._slants[: self._count]) * 1e-6 * WIDTH).astype(int)
        if shifts.any():
            columns = (np.arange(WIDTH) + shifts[:, None]) % WIDTH
            lines = np.take_along_axis(lines, columns, axis=1)
        data = np.ascontiguousarray(lines)
        return QImage(data.data, WIDTH, self._count, WIDTH, QImage.Format.Format_Grayscale8).copy()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        self._fit_height()

    def _fit_height(self) -> None:
        self.setFixedHeight(max(1, round(self._count * self.width() / WIDTH)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        if not self._count:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self.image())

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton and self.width() > 0:
            self.clicked.emit(min(max(event.position().x() / self.width(), 0.0), 1.0))


class FaxView(QScrollArea):
    """FaxImage in a scroll area which follows the newest line."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.picture = FaxImage()
        self.setWidget(self.picture)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(120)
        self._follow = True
        bar = self.verticalScrollBar()
        # Follow the bottom unless the operator has scrolled up.
        bar.valueChanged.connect(lambda value: setattr(self, "_follow", value >= bar.maximum()))
        bar.rangeChanged.connect(lambda _low, high: self._follow and bar.setValue(high))
