"""Иконки приложения и трея рисуются кодом — внешних ассетов не нужно."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap


def draw_logo(size: int = 256) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    margin = size * 0.05
    rect = QRectF(margin, margin, size - margin * 2, size - margin * 2)
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor("#4C8DFF"))
    gradient.setColorAt(1.0, QColor("#0B49C7"))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    radius = size * 0.23
    painter.drawRoundedRect(rect, radius, radius)

    white = QColor(255, 255, 255, 242)
    head_r = size * 0.135
    head_x, head_y = size * 0.40, size * 0.665
    stem_x = head_x + head_r * 0.86

    painter.setBrush(white)
    painter.drawEllipse(QPointF(head_x, head_y), head_r, head_r * 0.84)

    pen = QPen(white, max(1.5, size * 0.055))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(QPointF(stem_x, head_y - head_r * 0.35), QPointF(stem_x, size * 0.285))

    flag = QPainterPath(QPointF(stem_x, size * 0.285))
    flag.quadTo(QPointF(size * 0.60, size * 0.255), QPointF(size * 0.615, size * 0.44))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(flag)

    painter.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(draw_logo(size))
    return icon


def tray_icon() -> QIcon:
    return app_icon()


def make_note_glyph_icon(size: int, color: str = "#F3F6FB") -> QIcon:
    """Простая иконка-нота (используется в заглушках)."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font = QFont("Segoe UI Symbol")
    font.setPixelSize(int(size * 0.8))
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "\u266b")
    painter.end()
    return QIcon(pixmap)


def write_ico(path: str) -> bool:
    """Сохраняет многоразмерный .ico (для PyInstaller)."""
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [draw_logo(size).toImage() for size in sizes]
    # Qt умеет писать ICO только по одному изображению — берём 256 px,
    # Windows сам масштабирует его для панели задач.
    return bool(images[-1].save(path, "ICO"))
