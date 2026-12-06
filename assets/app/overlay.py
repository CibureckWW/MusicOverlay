"""Окно-оверлей: frameless-карточка с перетаскиванием, тенью и акрилом."""

from __future__ import annotations

import logging

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
)
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import Settings
from .media import MediaInfo
from .taskbar import TaskbarBand, find_taskbar, raise_over_taskbar, tray_reserve
from .theme import Palette, accent_from_image, mix, palette_for
from .widgets import CardFrame, CoverBadge, ElidedLabel, IconButton, ProgressLine
from .win32fx import apply_acrylic, apply_round_region, clear_region, disable_acrylic

log = logging.getLogger(__name__)


class OverlayWindow(QWidget):
    """Компактная плавающая карточка «сейчас играет»."""

    settings_requested = Signal()
    quit_requested = Signal()
    toggle_play_requested = Signal()
    previous_requested = Signal()
    next_requested = Signal()
    repeat_requested = Signal()
    settings_changed = Signal(object)
    position_changed = Signal(object)
    taskbar_position_changed = Signal(object)
    hide_requested = Signal()
    seek_requested = Signal(int)

    SHADOW_MARGIN = 24
    RADIUS = 18
    COMPACT_RADIUS = 12

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("MusicOverlay")

        self.settings = settings
        self._palette: Palette = palette_for(settings)
        self._info = MediaInfo()
        self._cover_key = ""
        self._cover_accent: QColor | None = None
        self._drag_offset: QPoint | None = None
        self._dragging = False
        self._anim: QParallelAnimationGroup | None = None
        self._shadow: QGraphicsDropShadowEffect | None = None
        self._margin = self.SHADOW_MARGIN
        self._home_pos = QPoint()
        self._compact = False
        self._band: TaskbarBand | None = None

        # Панель задач может переехать, измениться по высоте или исчезнуть
        # (смена разрешения, другой монитор). Раз в пару секунд проверяем
        # геометрию и мягко возвращаем полоску на место.
        self._taskbar_timer = QTimer(self)
        self._taskbar_timer.setInterval(1500)
        self._taskbar_timer.timeout.connect(self._refresh_taskbar)

        self._build_ui()
        self.apply_settings(settings)
        self._restore_position()

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.card = CardFrame(self)
        outer.addWidget(self.card)

        inner = QVBoxLayout(self.card)
        self.card_layout = inner
        inner.setContentsMargins(14, 13, 15, 12)
        inner.setSpacing(0)

        # --- большой вид (как раньше, просто в отдельном контейнере) -------
        self.big_row = QWidget(self.card)
        row = QHBoxLayout(self.big_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(13)

        self.cover = CoverBadge(self.big_row, size=84)
        row.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)

        # Колонку текста держим в обычном QWidget: вложенный QVBoxLayout
        # без альбома и источника сообщал максимальную ширину 120 px и не
        # растягивался. QWidget с Expanding-политикой заполняет всю строку.
        self.text_col_widget = QWidget(self.big_row)
        self.text_col_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        text_col = QVBoxLayout(self.text_col_widget)
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        text_col.addStretch(1)

        self.title = ElidedLabel(self.text_col_widget)
        self.artist = ElidedLabel(self.text_col_widget)
        # Минимальная ширина не даёт подписям исчезнуть на узкой карточке.
        self.title.setMinimumWidth(120)
        self.artist.setMinimumWidth(120)
        text_col.addWidget(self.title)
        text_col.addWidget(self.artist)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 2, 0, 0)
        meta_row.setSpacing(8)
        self.album = ElidedLabel(self.text_col_widget)
        self.source = ElidedLabel(self.text_col_widget)
        self.source.set_alignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        meta_row.addWidget(self.album, 1)
        meta_row.addWidget(self.source, 0)
        text_col.addLayout(meta_row)
        text_col.addStretch(1)

        row.addWidget(self.text_col_widget, 1)
        inner.addWidget(self.big_row)

        self.controls = QWidget(self.card)
        controls = QHBoxLayout(self.controls)
        controls.setContentsMargins(0, 10, 0, 0)
        controls.setSpacing(2)

        self.prev_btn = IconButton("prev", 32, parent=self.controls)
        self.play_btn = IconButton("play", 40, primary=True, parent=self.controls)
        self.next_btn = IconButton("next", 32, parent=self.controls)
        self.repeat_btn = IconButton("repeat", 30, parent=self.controls)

        for button, tip in (
            (self.prev_btn, "Предыдущий трек"),
            (self.play_btn, "Воспроизвести"),
            (self.next_btn, "Следующий трек"),
            (self.repeat_btn, "Повтор"),
        ):
            button.setToolTip(tip)
            button.setEnabled(False)

        self.prev_btn.clicked.connect(self.previous_requested.emit)
        self.play_btn.clicked.connect(self.toggle_play_requested.emit)
        self.next_btn.clicked.connect(self.next_requested.emit)
        self.repeat_btn.clicked.connect(self.repeat_requested.emit)

        controls.addSpacing(30)  # баланс под кнопку повтора справа
        controls.addStretch(1)
        controls.addWidget(self.prev_btn)
        controls.addWidget(self.play_btn)
        controls.addWidget(self.next_btn)
        controls.addStretch(1)
        controls.addWidget(self.repeat_btn)
        inner.addWidget(self.controls)

        self.progress_holder = QWidget(self.card)
        holder_layout = QVBoxLayout(self.progress_holder)
        # 1 px сверху + увеличенная область захвата 12 px = прежние 13 px,
        # поэтому карточка и полоска визуально не сдвигаются.
        holder_layout.setContentsMargins(0, 1, 0, 0)
        holder_layout.setSpacing(0)
        self.progress = ProgressLine(self.progress_holder, height=4, hit_height=12)
        holder_layout.addWidget(self.progress)
        inner.addWidget(self.progress_holder)

        # --- компактный вид для панели задач ------------------------------
        self.compact_row = QWidget(self.card)
        compact = QHBoxLayout(self.compact_row)
        compact.setContentsMargins(0, 0, 0, 0)
        compact.setSpacing(8)

        self.c_cover = CoverBadge(self.compact_row, size=24)
        compact.addWidget(self.c_cover, 0, Qt.AlignmentFlag.AlignVCenter)

        compact_text = QVBoxLayout()
        compact_text.setContentsMargins(0, 0, 0, 0)
        compact_text.setSpacing(0)
        self.c_title = ElidedLabel(self.compact_row)
        self.c_artist = ElidedLabel(self.compact_row)
        compact_text.addWidget(self.c_title)
        compact_text.addWidget(self.c_artist)
        compact.addLayout(compact_text, 1)

        self.c_prev = IconButton("prev", 22, parent=self.compact_row)
        self.c_play = IconButton("play", 24, primary=True, parent=self.compact_row)
        self.c_next = IconButton("next", 22, parent=self.compact_row)
        self.c_repeat = IconButton("repeat", 20, parent=self.compact_row)

        for button, tip in (
            (self.c_prev, "Предыдущий трек"),
            (self.c_play, "Воспроизвести"),
            (self.c_next, "Следующий трек"),
            (self.c_repeat, "Повтор"),
        ):
            button.setToolTip(tip)
            button.setEnabled(False)

        self.c_prev.clicked.connect(self.previous_requested.emit)
        self.c_play.clicked.connect(self.toggle_play_requested.emit)
        self.c_next.clicked.connect(self.next_requested.emit)
        self.c_repeat.clicked.connect(self.repeat_requested.emit)

        for button in (self.c_prev, self.c_play, self.c_next, self.c_repeat):
            compact.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.compact_row.hide()
        inner.addWidget(self.compact_row)

        # Тонкий прогресс рисуем поверх нижнего края полоски, чтобы не
        # отнимать у неё высоту панели задач.
        self.c_progress = ProgressLine(self.card, height=2, hit_height=10)
        self.c_progress.hide()

        self.progress.seek_requested.connect(self.seek_requested.emit)
        self.c_progress.seek_requested.connect(self.seek_requested.emit)

        self._set_placeholder()

    def _set_placeholder(self) -> None:
        self.title.set_text("Ничего не играет")
        self.artist.set_text("Включи музыку в плеере или браузере")
        self.album.set_text("")
        self.source.set_text("")
        self.c_title.set_text("Ничего не играет")
        self.c_artist.set_text("Включи музыку")
        self.cover.set_image(None)
        self.c_cover.set_image(None)
        self.progress.set_progress(0, 0)
        self.c_progress.set_progress(0, 0)

    # --------------------------------------------------------- public API
    def apply_settings(self, settings: Settings, cover_accent: QColor | None = None) -> None:
        self.settings = settings
        if cover_accent is not None:
            self._cover_accent = cover_accent

        compact = bool(settings.taskbar_mode)
        mode_changed = compact != self._compact
        self._compact = compact
        if compact:
            self._ensure_taskbar_band(force=mode_changed)

        palette = palette_for(settings, self._cover_accent)
        self._palette = palette
        glass = bool(settings.acrylic)
        # Внутри панели задач тени негде рисоваться: полоска должна совпадать
        # по высоте с панелью, поэтому внешние отступы убираем.
        self._margin = 0 if (glass or compact) else self.SHADOW_MARGIN
        self.layout().setContentsMargins(self._margin, self._margin, self._margin, self._margin)

        alpha = int(round(settings.opacity / 100.0 * 255))
        bg = QColor(palette.bg)
        bg.setAlpha(max(70, int(alpha * 0.55)) if glass else alpha)
        border = QColor(palette.border)
        if glass:
            border.setAlpha(max(26, border.alpha() // 2))
        radius = self.COMPACT_RADIUS if compact else self.RADIUS
        self.card.set_appearance(bg, border, radius, glass)

        # --- большой вид ---------------------------------------------------
        title_font = QFont(settings.font_family)
        title_font.setPixelSize(settings.title_size)
        title_font.setWeight(QFont.Weight.DemiBold)
        self.title.set_style(title_font, palette.accent)

        artist_font = QFont(settings.font_family)
        artist_font.setPixelSize(settings.subtitle_size)
        artist_font.setWeight(QFont.Weight.Medium)
        self.artist.set_style(artist_font, palette.fg)

        album_font = QFont(settings.font_family)
        album_font.setPixelSize(max(9, settings.subtitle_size - 1))
        self.album.set_style(album_font, palette.fg_muted)

        source_font = QFont(settings.font_family)
        source_font.setPixelSize(max(8, settings.subtitle_size - 3))
        source_font.setWeight(QFont.Weight.DemiBold)
        source_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
        self.source.set_style(source_font, palette.fg_muted)

        self.progress.set_colors(palette.accent, palette.track)
        self.cover.set_colors(mix(palette.bg, palette.accent, 0.18), palette.accent, 12)
        for button in (self.prev_btn, self.play_btn, self.next_btn, self.repeat_btn):
            button.set_colors(palette.fg, palette.bg, palette.accent)

        # --- компактный вид ------------------------------------------------
        _, height = self._compact_metrics()
        row_h = max(20, height - 8)
        if row_h < 32:
            compact_title_px = 11
        elif row_h < 38:
            compact_title_px = 12
        else:
            compact_title_px = 13

        compact_title_font = QFont(settings.font_family)
        compact_title_font.setPixelSize(compact_title_px)
        compact_title_font.setWeight(QFont.Weight.DemiBold)
        self.c_title.set_style(compact_title_font, palette.accent)

        compact_artist_font = QFont(settings.font_family)
        compact_artist_font.setPixelSize(max(8, compact_title_px - 2))
        compact_artist_font.setWeight(QFont.Weight.Medium)
        self.c_artist.set_style(compact_artist_font, palette.fg)

        self.c_progress.set_colors(palette.accent, palette.track)
        self.c_cover.set_colors(
            mix(palette.bg, palette.accent, 0.18), palette.accent, 8
        )
        for button in (self.c_prev, self.c_play, self.c_next, self.c_repeat):
            button.set_colors(palette.fg, palette.bg, palette.accent)

        self._apply_shadow(glass, palette)
        self._apply_mode_views()
        self._update_visibility()
        self._relayout()
        self._update_taskbar_timer()
        if mode_changed:
            self._restore_position()
            self._raise_if_taskbar()
        self._apply_win32()

    def set_media(self, info: MediaInfo) -> None:
        """Обновляет содержимое карточки (вызывается из контроллера)."""
        self._info = info

        if info.thumbnail and info.key != self._cover_key:
            image = QImage.fromData(info.thumbnail)
            if not image.isNull():
                self._cover_key = info.key
                self.cover.set_image(image)
                self.c_cover.set_image(image)
                accent = accent_from_image(image)
                if accent is not None and accent != self._cover_accent:
                    self._cover_accent = accent
                    if self.settings.accent_from_cover:
                        self.apply_settings(self.settings)
        elif not info.thumbnail and info.key != self._cover_key:
            self._cover_key = info.key
            self.cover.set_image(None)
            self.c_cover.set_image(None)
            if self.settings.accent_from_cover and self._cover_accent is not None:
                self._cover_accent = None
                self.apply_settings(self.settings)

        if info.has_session:
            title = info.title or info.app_name or "Без названия"
            artist = info.artist
            album = info.album
            if not artist and not album:
                artist = "Неизвестный исполнитель"
        else:
            title = "Ничего не играет"
            artist = "Включи музыку в плеере или браузере"
            album = ""

        self.title.set_text(title)
        self.artist.set_text(artist)
        self.album.set_text(album)
        self.source.set_text(info.app_name.upper() if info.app_name else "")

        self.c_title.set_text(title)
        self.c_artist.set_text(artist if info.has_session else "Включи музыку")
        tip = f"{artist} — {title}".strip(" —") if info.has_session else "Ничего не играет"
        if album:
            tip += f"\n{album}"
        if info.app_name:
            tip += f"\n{info.app_name}"
        self.compact_row.setToolTip(tip)

        self._sync_controls(info)
        self._update_visibility()
        self.progress.set_progress(info.position_ms, info.duration_ms)
        self.c_progress.set_progress(info.position_ms, info.duration_ms)
        self.setWindowTitle(f"{title} — {artist}" if info.has_session else "MusicOverlay")

    def reset_position(self) -> None:
        if self._compact:
            self.settings.taskbar_offset = None
            self._ensure_taskbar_band(force=True)
            self._restore_position()
            self.taskbar_position_changed.emit(None)
            return
        self.settings.pos = None
        self._restore_position()
        self.position_changed.emit(self.settings.pos)

    # --------------------------------------------------------- window fade
    def fade_in(self) -> None:
        """Появление: карточка выезжает от ближайшего края экрана и проявляется."""
        self._stop_fade()
        if self.isVisible() and self.windowOpacity() > 0.99:
            return

        target = QPoint(self._home_pos)
        visible = self.isVisible()
        if visible:
            start = self.pos()
        elif self._compact:
            start = target + self._slide_offset()
        else:
            start = self._clamp(target + self._slide_offset())
        if not visible:
            self.move(start)
            self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._raise_if_taskbar()
        self._animate(start, target, self.windowOpacity(), 1.0, 240)

    def fade_out(self) -> None:
        """Сворачивание: карточка уезжает к краю и растворяется."""
        if not self.isVisible():
            return
        self._stop_fade()
        start = self.pos()
        if self._compact:
            target = self._home_pos + self._slide_offset()
        else:
            target = self._clamp(self._home_pos + self._slide_offset())
        self._animate(start, target, self.windowOpacity(), 0.0, 200, hide_after=True)

    def _animate(
        self,
        start_pos: QPoint,
        end_pos: QPoint,
        start_opacity: float,
        end_opacity: float,
        duration: int,
        hide_after: bool = False,
    ) -> None:
        group = QParallelAnimationGroup(self)
        easing = (
            QEasingCurve.Type.OutCubic
            if end_opacity >= start_opacity
            else QEasingCurve.Type.InCubic
        )

        move = QPropertyAnimation(self, b"pos", group)
        move.setDuration(duration)
        move.setStartValue(start_pos)
        move.setEndValue(end_pos)
        move.setEasingCurve(easing)

        fade = QPropertyAnimation(self, b"windowOpacity", group)
        fade.setDuration(duration)
        fade.setStartValue(start_opacity)
        fade.setEndValue(end_opacity)
        fade.setEasingCurve(easing)

        group.addAnimation(move)
        group.addAnimation(fade)
        if hide_after:
            group.finished.connect(self._finish_hide)
        group.finished.connect(lambda: self._on_anim_finished(group))
        self._anim = group
        group.start()

    def _on_anim_finished(self, group: QParallelAnimationGroup) -> None:
        if self._anim is group:
            self._anim = None
        group.deleteLater()

    def _slide_offset(self) -> QPoint:
        """Вектор наружу от края экрана (или панели задач) — направление анимации."""
        if self._compact:
            edge = self._band.edge if self._band is not None else "bottom"
            return {
                "bottom": QPoint(0, 18),
                "top": QPoint(0, -18),
                "left": QPoint(-18, 0),
                "right": QPoint(18, 0),
            }[edge]
        screen = QGuiApplication.screenAt(self._home_pos) or QGuiApplication.primaryScreen()
        if screen is None:
            return QPoint(0, 18)
        geo = screen.availableGeometry()
        rect = QRect(self._home_pos, self.size())
        options = (
            (rect.left() - geo.left(), QPoint(-1, 0)),
            (geo.right() - rect.right(), QPoint(1, 0)),
            (rect.top() - geo.top(), QPoint(0, -1)),
            (geo.bottom() - rect.bottom(), QPoint(0, 1)),
        )
        distance, direction = min(options, key=lambda item: item[0])
        if distance < 0:
            direction = QPoint(0, 1)
        offset = QPoint(direction.x() * 18, direction.y() * 18)
        if self._clamp(self._home_pos + offset) == self._home_pos:
            # У края нет места для выезда — едем с противоположной стороны.
            offset = QPoint(-offset.x(), -offset.y())
        return offset

    def _finish_hide(self) -> None:
        self.hide()
        self.setWindowOpacity(1.0)
        self.move(self._home_pos)
        self._anim = None

    def _stop_fade(self) -> None:
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

    # ------------------------------------------------------------ internals
    def _sync_controls(self, info: MediaInfo) -> None:
        """Иконки и доступность кнопок под текущее состояние плеера."""
        has_session = bool(info.has_session)
        play_tip = "Пауза" if info.is_playing else "Воспроизвести"

        for button in (self.play_btn, self.c_play):
            button.set_kind("pause" if info.is_playing else "play")
            button.setToolTip(play_tip)

        mode = info.repeat_mode if info.repeat_mode in ("none", "list", "track") else "none"
        repeat_ok = has_session and bool(info.repeat_supported)
        repeat_tip = (
            {
                "none": "Повтор: выключен",
                "list": "Повтор: все треки",
                "track": "Повтор: текущий трек",
            }[mode]
            if repeat_ok
            else "Повтор не поддерживается этим плеером"
        )
        for button in (self.repeat_btn, self.c_repeat):
            button.set_kind("repeat_one" if mode == "track" else "repeat")
            button.set_active(mode != "none")
            button.setEnabled(repeat_ok)
            button.setToolTip(repeat_tip)

        for button in (
            self.prev_btn,
            self.play_btn,
            self.next_btn,
            self.c_prev,
            self.c_play,
            self.c_next,
        ):
            button.setEnabled(has_session)

    def _update_visibility(self) -> None:
        show_progress = self.settings.show_progress and self._info.duration_ms > 0
        if self._compact:
            self.progress_holder.setVisible(False)
            self.c_progress.setVisible(show_progress)
        else:
            self.c_progress.setVisible(False)
            if self.progress_holder.isHidden() == show_progress:
                self.progress_holder.setVisible(show_progress)
                self._relayout()
        self.source.setVisible(self.settings.show_source and bool(self._info.app_name))
        self.album.setVisible(bool(self._info.album))

    def _relayout(self) -> None:
        if self._compact:
            width, height = self._compact_metrics()
            self.card_layout.setContentsMargins(10, 4, 10, 4)
            self.card_layout.setSpacing(0)
            self.card.setFixedSize(width, height)
            self.setFixedSize(width, height)
            self._layout_compact(width, height)
            self.card_layout.activate()
            return

        self.card_layout.setContentsMargins(14, 13, 15, 12)
        self.card_layout.setSpacing(0)
        self.card.setFixedWidth(self.settings.width)
        self.card_layout.activate()
        height = max(110, self.card.sizeHint().height())
        self.card.setFixedHeight(height)
        self.setFixedSize(
            self.settings.width + self._margin * 2,
            height + self._margin * 2,
        )

    def _layout_compact(self, width: int, height: int) -> None:
        """Подгоняет обложку, шрифты и кнопки под высоту панели задач."""
        row_h = max(20, height - 8)
        cover = max(20, min(row_h, height - 12))
        self.c_cover.setFixedSize(cover, cover)
        self.compact_row.setFixedHeight(row_h)

        button = max(18, min(row_h - 6, 24))
        sizes = (
            (self.c_prev, button),
            (self.c_play, min(row_h, button + 2)),
            (self.c_next, button),
            (self.c_repeat, max(16, button - 2)),
        )
        for widget, size in sizes:
            widget.setFixedSize(size, size)

        # Область захвата 10 px, а сама 2-пиксельная полоска остаётся
        # на прежнем месте — у нижнего края панели задач.
        self.c_progress.setGeometry(10, max(0, height - 12), max(0, width - 20), 10)
        self.c_progress.raise_()

    def _apply_shadow(self, glass: bool, palette: Palette) -> None:
        # В компактном режиме вокруг полоски нет полей, поэтому и тени нет:
        # она всё равно обрезалась бы границей панели задач.
        if glass or self._compact:
            if self._shadow is not None:
                # setGraphicsEffect(None) удаляет эффект — ссылку тоже сбрасываем.
                self.card.setGraphicsEffect(None)
                self._shadow = None
            return
        if self._shadow is None:
            shadow = QGraphicsDropShadowEffect(self.card)
            shadow.setBlurRadius(38)
            shadow.setOffset(0, 10)
            self.card.setGraphicsEffect(shadow)
            self._shadow = shadow
        color = QColor(0, 0, 0, 130) if palette.is_dark else QColor(15, 20, 30, 80)
        self._shadow.setColor(color)

    def _apply_win32(self) -> None:
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if self.settings.acrylic:
            base = self._palette.bg
            apply_acrylic(hwnd, (base.red(), base.green(), base.blue()), alpha=170)
            apply_round_region(hwnd, self.width(), self.height(), self._card_radius())
        else:
            disable_acrylic(hwnd)
            clear_region(hwnd)

    def _card_radius(self) -> int:
        return self.COMPACT_RADIUS if self._compact else self.RADIUS

    def _clamp(self, position: QPoint) -> QPoint:
        if self._compact:
            return self._clamp_to_taskbar(position)
        screen = QGuiApplication.screenAt(position) or QGuiApplication.primaryScreen()
        if screen is None:
            return position
        geo = screen.availableGeometry()
        x = max(geo.left(), min(position.x(), geo.right() - self.width() + 1))
        y = max(geo.top(), min(position.y(), geo.bottom() - self.height() + 1))
        return QPoint(x, y)

    def _restore_position(self) -> None:
        if self._compact:
            self._ensure_taskbar_band(force=True)
            self._home_pos = self._taskbar_position()
            self.move(self._home_pos)
            return

        if self.settings.pos:
            target = QPoint(int(self.settings.pos[0]), int(self.settings.pos[1]))
        else:
            screen = QGuiApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
            if geo is None:
                target = QPoint(60, 60)
            else:
                target = QPoint(geo.right() - self.width() - 36, geo.top() + 36)
        self._home_pos = self._clamp(target)
        self.move(self._home_pos)

    # ------------------------------------------------------ панель задач
    def _target_screen(self):
        # Закреплённая полоска возвращается на тот же монитор, даже если
        # большая карточка последний раз была на другом.
        if self._compact and self.settings.taskbar_screen:
            for screen in QGuiApplication.screens():
                if screen.name() == self.settings.taskbar_screen:
                    return screen
        point = self._home_pos
        if point.isNull() and self.settings.pos:
            point = QPoint(int(self.settings.pos[0]), int(self.settings.pos[1]))
        if point.isNull():
            point = self.frameGeometry().center()
        return (
            QGuiApplication.screenAt(point)
            or self.screen()
            or QGuiApplication.primaryScreen()
        )

    def _ensure_taskbar_band(self, force: bool = False) -> TaskbarBand | None:
        band = find_taskbar(self._target_screen())
        if force or band != self._band:
            self._band = band
        return self._band

    def _compact_metrics(self) -> tuple[int, int]:
        """Размер полоски: высота — по панели задач, ширина — из настроек."""
        band = self._band
        thickness = band.thickness if band is not None else 40
        height = max(34, min(52, int(thickness) - 4))
        width = int(round(self.settings.width * 0.72))
        width = max(280, min(360, width))
        screen = self._target_screen()
        if screen is not None:
            width = min(width, max(220, screen.geometry().width() - 24))
        return width, height

    def _apply_mode_views(self) -> None:
        self.big_row.setVisible(not self._compact)
        self.controls.setVisible(not self._compact)
        self.compact_row.setVisible(self._compact)
        if not self._compact:
            self.c_progress.hide()

    def _update_taskbar_timer(self) -> None:
        if self._compact:
            if not self._taskbar_timer.isActive():
                self._taskbar_timer.start()
        else:
            self._taskbar_timer.stop()

    def _raise_if_taskbar(self) -> None:
        if not self._compact or not self.isVisible():
            return
        try:
            raise_over_taskbar(int(self.winId()))
        except Exception:
            pass

    def _refresh_taskbar(self) -> None:
        """Возвращает полоску на панель, если та переехала или изменилась."""
        if not self._compact:
            return
        if not self.isVisible() or self._dragging:
            return
        screen = self._target_screen()
        band = find_taskbar(screen)
        if band != self._band:
            self._band = band
            self.apply_settings(self.settings)
            self._restore_position()
        self._raise_if_taskbar()

    def _taskbar_position(self) -> QPoint:
        band = self._band
        screen = self._target_screen()
        if band is None:
            geo = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 720)
            return QPoint(
                max(geo.left(), geo.right() - self.width() - 16),
                max(geo.top(), geo.bottom() - self.height() - 16),
            )

        width, height = self.width(), self.height()
        offset = self.settings.taskbar_offset
        if band.horizontal:
            y = band.rect.top() + (band.rect.height() - height) // 2
            if offset is None:
                reserve = tray_reserve(screen, band) + 8
                x = band.rect.right() - width - reserve
            else:
                x = band.rect.left() + int(offset)
            x = max(band.rect.left() + 4, min(x, band.rect.right() - width - 3))
            return QPoint(x, y)

        geo = screen.geometry() if screen is not None else band.rect
        if band.edge == "left":
            x = band.rect.right() + 6
        else:
            x = band.rect.left() - width - 6
        if offset is None:
            y = geo.top() + (geo.height() - height) // 2
        else:
            y = band.rect.top() + int(offset)
        y = max(geo.top() + 4, min(y, geo.bottom() - height - 3))
        return QPoint(x, y)

    def _clamp_to_taskbar(self, position: QPoint) -> QPoint:
        band = self._band
        if band is None:
            screen = QGuiApplication.screenAt(position) or QGuiApplication.primaryScreen()
            if screen is None:
                return position
            geo = screen.availableGeometry()
            x = max(geo.left(), min(position.x(), geo.right() - self.width() + 1))
            y = max(geo.top(), min(position.y(), geo.bottom() - self.height() + 1))
            return QPoint(x, y)

        if band.horizontal:
            x = max(
                band.rect.left() + 4,
                min(position.x(), band.rect.right() - self.width() - 3),
            )
            y = band.rect.top() + (band.rect.height() - self.height()) // 2
            return QPoint(x, y)

        screen = self._target_screen()
        geo = screen.geometry() if screen is not None else band.rect
        y = max(geo.top() + 4, min(position.y(), geo.bottom() - self.height() - 3))
        x = band.rect.right() + 6 if band.edge == "left" else band.rect.left() - self.width() - 6
        return QPoint(x, y)

    def _save_taskbar_offset(self) -> None:
        band = self._band
        if band is None:
            return
        if band.horizontal:
            offset = self.x() - band.rect.left()
        else:
            offset = self.y() - band.rect.top()
        screen = self._target_screen()
        if screen is not None:
            self.settings.taskbar_screen = screen.name()
        self.settings.taskbar_offset = int(offset)
        self.taskbar_position_changed.emit(int(offset))

    # --------------------------------------------------------------- events
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.settings.acrylic:
            try:
                apply_round_region(
                    int(self.winId()), self.width(), self.height(), self._card_radius()
                )
            except Exception:
                pass

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_win32()
        self._raise_if_taskbar()

    def enterEvent(self, event) -> None:  # noqa: N802
        if not self.settings.pinned:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._anim is not None:
                self._stop_fade()
                self.setWindowOpacity(1.0)
                self._home_pos = self.pos()
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (
            self._drag_offset is not None
            and not self.settings.pinned
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(self._clamp(target))
            if not self._dragging:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            if self._dragging:
                self._dragging = False
                self.unsetCursor()
                self._home_pos = self.pos()
                if self._compact:
                    self._save_taskbar_offset()
                else:
                    self.settings.pos = [self.x(), self.y()]
                    self.position_changed.emit(self.settings.pos)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
            self.toggle_play_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        palette = self._palette
        menu = QMenu(self)
        bg = palette.bg.name()
        fg = palette.fg.name()
        muted = palette.fg_muted.name()
        accent = palette.accent.name()
        hover = mix(palette.bg, palette.fg, 0.12).name()
        border = f"rgba({palette.border.red()},{palette.border.green()},{palette.border.blue()},0.35)"
        menu.setStyleSheet(
            f"""
            QMenu {{
                background: {bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 10px;
                padding: 6px;
                font-family: "{self.settings.font_family}";
                font-size: 12px;
            }}
            QMenu::item {{
                padding: 7px 20px 7px 14px;
                border-radius: 6px;
            }}
            QMenu::item:selected {{ background: {hover}; }}
            QMenu::item:disabled {{ color: {muted}; }}
            QMenu::separator {{
                height: 1px;
                background: {border};
                margin: 5px 8px;
            }}
            QMenu::indicator {{ width: 0px; }}
            """
        )

        play_text = "Пауза" if self._info.is_playing else "Продолжить"
        toggle_action = menu.addAction(play_text)
        toggle_action.setEnabled(self._info.has_session)
        toggle_action.triggered.connect(self.toggle_play_requested.emit)

        menu.addSeparator()
        taskbar_action = menu.addAction(
            "Вернуть на рабочий стол" if self._compact else "Перенести на панель задач"
        )
        taskbar_action.triggered.connect(self._toggle_taskbar_mode)

        menu.addSeparator()
        settings_action = menu.addAction("Настройки…")
        settings_action.triggered.connect(self.settings_requested.emit)

        pin_action = menu.addAction(self.pin_action_text())
        pin_action.setCheckable(True)
        pin_action.setChecked(self.settings.pinned)
        pin_action.triggered.connect(self._toggle_pin)

        hide_action = menu.addAction("Скрыть виджет")
        hide_action.triggered.connect(self.hide_requested.emit)

        menu.addSeparator()
        quit_action = menu.addAction("Выход")
        quit_action.triggered.connect(self.quit_requested.emit)

        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        menu.exec(event.globalPos())

    def pin_action_text(self) -> str:
        """Подпись пункта закрепления под текущий режим и состояние."""
        if self._compact:
            return (
                "Открепить от панели задач"
                if self.settings.pinned
                else "Закрепить на панели задач"
            )
        return "Открепить" if self.settings.pinned else "Закрепить на месте"

    def _toggle_pin(self) -> None:
        updated = self.settings.copy()
        updated.pinned = not updated.pinned
        self.settings_changed.emit(updated)

    def _toggle_taskbar_mode(self) -> None:
        """Компактная полоска на панели задач ↔ большая карточка."""
        updated = self.settings.copy()
        updated.taskbar_mode = not updated.taskbar_mode
        if updated.taskbar_mode:
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                updated.taskbar_screen = screen.name()
        self.settings_changed.emit(updated)
