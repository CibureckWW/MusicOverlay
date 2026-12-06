"""Демо-режим (--demo): синтетические треки для проверки вида без плеера."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen

from .media import MediaInfo


class DemoMediaWorker(QObject):
    """Имитирует плеер: меняет треки и «проигрывает» их по таймеру."""

    updated = Signal(object)

    TRACKS = [
        ("Wonderwall - Remastered", "Oasis", "(What's The Story) Morning Glory?", "Spotify", 258, ("#1B4F8A", "#7FB2FF")),
        ("Пятница", "Молчат Дома", "Этажи", "Яндекс Музыка", 214, ("#5A2E5E", "#E38AB0")),
        ("Instant Crush", "Daft Punk", "Random Access Memories", "Chrome", 337, ("#8A4B1B", "#FFD08A")),
        ("Midnight City", "M83", "Hurry Up, We're Dreaming", "Spotify", 243, ("#183B4F", "#7BE0D2")),
    ]

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._index = 0
        self._position = 0.0
        self._playing = True
        self._repeat = "none"
        self._covers: dict[int, bytes] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ api
    def start(self) -> None:
        self._timer.start()
        self._tick()

    def stop(self) -> None:
        self._timer.stop()

    def send_command(self, name: str, value: int | None = None) -> None:
        if name == "toggle":
            self._playing = not self._playing
            self._tick()
        elif name in ("next", "prev"):
            step = 1 if name == "next" else -1
            self._index = (self._index + step) % len(self.TRACKS)
            self._position = 0.0
            self._tick()
        elif name == "repeat":
            self._repeat = {"none": "list", "list": "track", "track": "none"}[
                self._repeat
            ]
            self._tick()
        elif name == "seek" and value is not None:
            duration = float(self.TRACKS[self._index][4])
            self._position = max(0.0, min(duration, int(value) / 1000.0))
            self._tick()

    # ------------------------------------------------------------ internals
    def _tick(self) -> None:
        title, artist, album, app, duration, colors = self.TRACKS[self._index]
        if self._playing:
            self._position += 0.4
            if self._position >= duration:
                self._index = (self._index + 1) % len(self.TRACKS)
                self._position = 0.0
                title, artist, album, app, duration, colors = self.TRACKS[self._index]

        self.updated.emit(
            MediaInfo(
                has_session=True,
                is_playing=self._playing,
                title=title,
                artist=artist,
                album=album,
                app_id=app,
                app_name=app,
                position_ms=int(self._position * 1000),
                duration_ms=duration * 1000,
                thumbnail=self._cover(self._index),
                repeat_mode=self._repeat,
                repeat_supported=True,
            )
        )

    def _cover(self, index: int) -> bytes:
        if index in self._covers:
            return self._covers[index]

        _, artist, _, _, _, (c1, c2) = self.TRACKS[index]
        size = 320
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(c1))

        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gradient = QLinearGradient(0, 0, size, size)
        gradient.setColorAt(0.0, QColor(c2))
        gradient.setColorAt(1.0, QColor(c1))
        painter.fillRect(image.rect(), gradient)

        painter.setPen(Qt.PenStyle.NoPen)
        for step, alpha in ((0.52, 40), (0.40, 34), (0.28, 30)):
            painter.setBrush(QColor(255, 255, 255, alpha))
            radius = size * step
            painter.drawEllipse(QRectF(size * 0.5 - radius, size * 0.5 - radius, radius * 2, radius * 2))

        painter.setBrush(QColor(12, 16, 22, 220))
        painter.drawEllipse(QRectF(size * 0.38, size * 0.38, size * 0.24, size * 0.24))
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawEllipse(QRectF(size * 0.47, size * 0.47, size * 0.06, size * 0.06))

        font = QFont("Segoe UI")
        font.setPixelSize(int(size * 0.11))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QPen(QColor(255, 255, 255, 235)))
        painter.drawText(
            QRectF(0, size * 0.80, size, size * 0.14),
            Qt.AlignmentFlag.AlignCenter,
            artist[:18],
        )
        painter.end()

        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        data = bytes(buffer.data())
        buffer.close()
        self._covers[index] = data
        return data
