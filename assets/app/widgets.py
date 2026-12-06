"""Кастомные виджеты карточки: обложка, обрезаемый текст, прогресс, фон."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QFrame, QSizePolicy, QWidget

from .theme import mix


class ElidedLabel(QWidget):
    """Однострочный текст с многоточием — быстрее и аккуратнее QLabel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._color = QColor("#FFFFFF")
        self._align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    # ------------------------------------------------------------------ api
    def set_text(self, text: str) -> None:
        text = text or ""
        if text != self._text:
            self._text = text
            self.setToolTip(text)
            self.update()

    def text(self) -> str:
        return self._text

    def set_alignment(self, align: Qt.AlignmentFlag) -> None:
        self._align = align
        self.update()

    def set_style(self, font: QFont, color: QColor) -> None:
        self.setFont(font)
        self._color = QColor(color)
        self.setFixedHeight(max(12, QFontMetrics(font).height()))
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        metrics = QFontMetrics(self.font())
        return QSize(metrics.horizontalAdvance(self._text), metrics.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        return QSize(0, QFontMetrics(self.font()).height())

    # ---------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if not self._text:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self.font())
        painter.setPen(self._color)
        metrics = QFontMetrics(self.font())
        available = max(0, self.width() - 2)
        text = metrics.elidedText(self._text, Qt.TextElideMode.ElideRight, available)
        painter.drawText(self.rect(), self._align, text)


class CoverBadge(QWidget):
    """Обложка альбома со скруглением; при отсутствии картинки — заглушка."""

    def __init__(self, parent: QWidget | None = None, size: int = 84) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._image: QImage | None = None
        self._accent = QColor("#7FB2FF")
        self._bg = QColor("#1B2129")
        self._radius = 12

    def set_image(self, image: QImage | None) -> None:
        self._image = image if image is not None and not image.isNull() else None
        self.update()

    def set_colors(self, bg: QColor, accent: QColor, radius: int = 12) -> None:
        self._bg = QColor(bg)
        self._accent = QColor(accent)
        self._radius = radius
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        painter.save()
        painter.setClipPath(path)
        if self._image is not None:
            pixmap = QPixmap.fromImage(self._image)
            scaled = pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        else:
            gradient = QLinearGradient(0, 0, 0, self.height())
            gradient.setColorAt(0.0, mix(self._bg, self._accent, 0.30))
            gradient.setColorAt(1.0, self._bg)
            painter.fillRect(self.rect(), gradient)
            font = QFont("Segoe UI Symbol")
            font.setPixelSize(int(self.height() * 0.40))
            painter.setFont(font)
            note = QColor(self._accent)
            note.setAlpha(190)
            painter.setPen(note)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "\u266b")
        painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        border = QColor(0, 0, 0, 26) if self._bg.lightnessF() > 0.6 else QColor(255, 255, 255, 34)
        painter.setPen(QPen(border, 1))
        painter.drawPath(path)


class ProgressLine(QWidget):
    """Тонкая полоска прогресса; по ней можно перематывать трек.

    Визуальная высота полоски и область захвата мыши различаются: снаружи
    виджет остаётся таким же тонким, но навести и попасть по нему проще.
    Полоска прижата к нижнему краю виджета, чтобы вёрстка не сдвигалась.
    """

    seek_requested = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        height: int = 4,
        hit_height: int | None = None,
    ) -> None:
        super().__init__(parent)
        self._bar_height = max(1, int(height))
        self._hit_height = max(
            self._bar_height, int(height if hit_height is None else hit_height)
        )
        self.setFixedHeight(self._hit_height)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._ratio = 0.0
        self._duration_ms = 0
        self._accent = QColor("#7FB2FF")
        self._track = QColor(255, 255, 255, 38)
        self._hover = False
        self._dragging = False
        self._hover_ratio = 0.0

    # ------------------------------------------------------------------ api
    def set_colors(self, accent: QColor, track: QColor) -> None:
        self._accent = QColor(accent)
        self._track = QColor(track)
        self.update()

    def set_progress(self, position_ms: int, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        ratio = 0.0
        if self._duration_ms > 0:
            ratio = max(0.0, min(1.0, position_ms / self._duration_ms))
        if abs(ratio - self._ratio) > 0.0005:
            self._ratio = ratio
            self.update()
        if self._duration_ms <= 0:
            self._hover = False
            self._dragging = False
            self._hover_ratio = 0.0
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _seekable(self) -> bool:
        return self._duration_ms > 0

    def _ratio_at(self, x: float) -> float:
        width = max(1.0, float(self.width()))
        return max(0.0, min(1.0, x / width))

    # --------------------------------------------------------------- events
    def enterEvent(self, event) -> None:  # noqa: N802
        if self._seekable():
            self._hover = True
            self._hover_ratio = self._ratio
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if not self._dragging:
            self._hover = False
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._seekable():
            self._dragging = True
            self._hover = True
            self._hover_ratio = self._ratio_at(event.position().x())
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._seekable():
            self._hover = True
            self._hover_ratio = self._ratio_at(event.position().x())
            self.update()
            if self._dragging:
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            ratio = self._ratio_at(event.position().x())
            self._hover_ratio = ratio
            self._hover = True
            self.update()
            if self._duration_ms > 0:
                self.seek_requested.emit(int(round(ratio * self._duration_ms)))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        bar_height = float(self._bar_height)
        bar_top = float(self.height() - self._bar_height)
        radius = bar_height / 2.0
        painter.setBrush(self._track)
        painter.drawRoundedRect(
            QRectF(0, bar_top, self.width(), bar_height), radius, radius
        )

        if self._ratio > 0:
            width = max(bar_height, self.width() * self._ratio)
            painter.setBrush(self._accent)
            painter.drawRoundedRect(
                QRectF(0, bar_top, width, bar_height), radius, radius
            )

        # При наведении/перетаскивании показываем тонкий «бегунок»,
        # не меняя обычный вид полоски.
        if self._seekable() and (self._hover or self._dragging):
            x = self._hover_ratio * max(0, self.width() - 1)
            pen = QPen(self._accent, 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(
                QPointF(x, max(0.0, bar_top - 5.0)),
                QPointF(x, bar_top + bar_height),
            )


class CardFrame(QFrame):
    """Фон карточки: скруглённый прямоугольник с мягким градиентом и рамкой."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        # Не делаем карточку прозрачной для мыши: иначе кнопки внутри неё
        # перестанут получать клики. Пустые места всё равно пропускают событие
        # к окну — QFrame не принимает mousePressEvent.
        self._bg = QColor(16, 19, 24, 240)
        self._bg_top = QColor(22, 26, 33, 240)
        self._border = QColor(255, 255, 255, 30)
        self._radius = 18
        self._glass = False

    def set_appearance(self, bg: QColor, border: QColor, radius: int = 18, glass: bool = False) -> None:
        self._bg = QColor(bg)
        self._border = QColor(border)
        self._radius = radius
        self._glass = glass
        if bg.lightnessF() > 0.5:
            self._bg_top = mix(bg, QColor(255, 255, 255, 255), 0.25)
        else:
            self._bg_top = mix(bg, QColor(255, 255, 255, 255), 0.06)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0.0, self._bg_top)
        gradient.setColorAt(1.0, self._bg)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(path)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(self._border, 1))
        painter.drawPath(path)


class IconButton(QWidget):
    """Круглая кнопка плеера с иконкой, нарисованной через QPainter.

    `kind`: play | pause | prev | next | repeat | repeat_one.
    `primary` — залитая круговая кнопка (как play в референсе).
    """

    clicked = Signal()

    def __init__(
        self,
        kind: str = "play",
        size: int = 32,
        primary: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._kind = kind
        self._primary = primary
        self._active = False
        self._hover = False
        self._pressed = False
        self._fg = QColor("#F3F6FB")
        self._bg = QColor("#101318")
        self._accent = QColor("#7FB2FF")

        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # ------------------------------------------------------------------ api
    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def kind(self) -> str:
        return self._kind

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.update()

    def set_colors(self, fg: QColor, bg: QColor, accent: QColor) -> None:
        self._fg = QColor(fg)
        self._bg = QColor(bg)
        self._accent = QColor(accent)
        self.update()

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802 (Qt API)
        super().setEnabled(enabled)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if enabled
            else Qt.CursorShape.ArrowCursor
        )
        self.update()

    # --------------------------------------------------------------- events
    def enterEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled():
            self._hover = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            inside = self.rect().contains(event.position().toPoint())
            self.update()
            if inside and self.isEnabled():
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        enabled = self.isEnabled()

        if self._primary:
            base = QColor(self._fg)
            if not enabled:
                base.setAlpha(90)
            elif self._pressed:
                base = mix(base, self._accent, 0.28)
            elif self._hover:
                base = mix(base, self._accent, 0.16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(base)
            painter.drawEllipse(rect)
            icon = QColor(self._bg)
            if not enabled:
                icon.setAlpha(110)
        else:
            if enabled and (self._hover or self._pressed):
                halo = QColor(self._fg)
                halo.setAlpha(34 if self._pressed else 18)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(rect)
            icon = QColor(self._accent if self._active else self._fg)
            if not enabled:
                icon.setAlpha(70)
            elif not self._active:
                icon.setAlpha(205)

        self._paint_icon(painter, icon)
        painter.end()

    def _paint_icon(self, painter: QPainter, color: QColor) -> None:
        side = float(min(self.width(), self.height()))
        painter.save()
        painter.translate((self.width() - side) / 2.0, (self.height() - side) / 2.0)
        painter.scale(side / 24.0, side / 24.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        kind = self._kind
        if kind == "play":
            path = QPainterPath()
            path.moveTo(9.4, 6.4)
            path.lineTo(18.3, 12.0)
            path.lineTo(9.4, 17.6)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind == "pause":
            painter.drawRoundedRect(QRectF(8.1, 6.5, 2.9, 11.0), 1.3, 1.3)
            painter.drawRoundedRect(QRectF(13.0, 6.5, 2.9, 11.0), 1.3, 1.3)
        elif kind == "prev":
            painter.drawRoundedRect(QRectF(6.0, 6.5, 2.6, 11.0), 1.2, 1.2)
            path = QPainterPath()
            path.moveTo(17.7, 6.4)
            path.lineTo(17.7, 17.6)
            path.lineTo(9.2, 12.0)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind == "next":
            painter.drawRoundedRect(QRectF(15.4, 6.5, 2.6, 11.0), 1.2, 1.2)
            path = QPainterPath()
            path.moveTo(6.3, 6.4)
            path.lineTo(6.3, 17.6)
            path.lineTo(14.8, 12.0)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind in ("repeat", "repeat_one"):
            self._paint_repeat(painter, color)
        painter.restore()

    def _paint_repeat(self, painter: QPainter, color: QColor) -> None:
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Верхняя половина петли: слева направо, затем вниз по правому краю.
        top = QPainterPath()
        top.moveTo(8.6, 8.0)
        top.lineTo(15.0, 8.0)
        top.quadTo(19.0, 8.0, 19.0, 12.0)
        top.lineTo(19.0, 13.2)
        painter.drawPath(top)

        # Нижняя половина: справа налево, затем вверх по левому краю.
        bottom = QPainterPath()
        bottom.moveTo(15.4, 16.0)
        bottom.lineTo(9.0, 16.0)
        bottom.quadTo(5.0, 16.0, 5.0, 12.0)
        bottom.lineTo(5.0, 10.8)
        painter.drawPath(bottom)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        down = QPainterPath()
        down.moveTo(19.0, 17.4)
        down.lineTo(16.9, 13.5)
        down.lineTo(21.1, 13.5)
        down.closeSubpath()
        painter.drawPath(down)

        up = QPainterPath()
        up.moveTo(5.0, 6.6)
        up.lineTo(2.9, 10.5)
        up.lineTo(7.1, 10.5)
        up.closeSubpath()
        painter.drawPath(up)

        if self._kind == "repeat_one":
            font = QFont(self.font())
            font.setPixelSize(8)
            font.setWeight(QFont.Weight.Bold)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QRectF(0, 0, 24, 24), Qt.AlignmentFlag.AlignCenter, "1")
