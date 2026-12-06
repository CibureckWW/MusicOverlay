"""Окно настроек: тема, прозрачность, шрифты, поведение виджета."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFontComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .analytics import AnalyticsStats, format_today, format_total, plural_ru
from .config import Settings
from .theme import Palette, mix, palette_for
from .widgets import ElidedLabel


class SettingsDialog(QDialog):
    """Немодальный диалог: все изменения применяются к оверлею сразу."""

    changed = Signal(object)
    reset_position_requested = Signal()
    show_widget_requested = Signal()
    stats_requested = Signal()

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("MusicOverlay — настройки")
        self.setMinimumWidth(520)
        self._settings = settings.copy()
        self._loading = True
        self._style_signature: tuple | None = None
        self._stats = AnalyticsStats()
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(7000)
        self._stats_timer.timeout.connect(self._refresh_stats)
        self._build_ui()
        self.load_from(settings)
        self._loading = False
        self._restyle()
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height() if screen is not None else 820
        # На невысоких экранах (768 px) окно не должно уезжать за край:
        # содержимое и так прокручивается.
        self.resize(540, max(560, min(820, available - 60)))

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        header = QLabel("MusicOverlay")
        header.setObjectName("h1")
        subtitle = QLabel("Виджет «сейчас играет». Изменения применяются сразу.")
        subtitle.setObjectName("sub")
        root.addWidget(header)
        root.addWidget(subtitle)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("tabs")
        self.tabs.setDocumentMode(True)
        self.settings_page = self._build_settings_page()
        self.stats_page = self._build_stats_page()
        self.tabs.addTab(self.settings_page, "Настройки")
        self.tabs.addTab(self.stats_page, "Статистика")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.reset_btn = QPushButton("Сбросить позицию")
        self.reset_btn.setObjectName("ghost")
        self.reset_btn.clicked.connect(self.reset_position_requested.emit)
        self.show_btn = QPushButton("Показать виджет")
        self.show_btn.setObjectName("ghost")
        self.show_btn.clicked.connect(self.show_widget_requested.emit)
        self.done_btn = QPushButton("Готово")
        self.done_btn.setObjectName("primary")
        self.done_btn.clicked.connect(self.close)
        footer.addWidget(self.reset_btn)
        footer.addWidget(self.show_btn)
        footer.addStretch(1)
        footer.addWidget(self.done_btn)
        root.addLayout(footer)

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        container = QWidget()
        content = QVBoxLayout(container)
        content.setContentsMargins(0, 4, 4, 4)
        content.setSpacing(12)

        content.addWidget(self._build_appearance_group())
        content.addWidget(self._build_glass_group())
        content.addWidget(self._build_type_group())
        content.addWidget(self._build_mode_group())
        content.addWidget(self._build_behavior_group())
        content.addStretch(1)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return page

    def _build_stats_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("statsPage")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 8, 4, 4)
        layout.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        hint = QLabel("Считаются треки, игравшие непрерывно дольше 30 секунд.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        self.refresh_btn = QPushButton("Обновить")
        self.refresh_btn.setObjectName("ghost")
        self.refresh_btn.clicked.connect(self._refresh_stats)
        top.addWidget(hint, 1)
        top.addWidget(self.refresh_btn, 0)
        layout.addLayout(top)

        today, today_layout = self._group("Сессия — сегодня")
        cards = QHBoxLayout()
        cards.setSpacing(8)
        card_tracks, self.tracks_value, self.tracks_sub = self._stat_card("Треков")
        card_artist, self.artist_value, self.artist_sub = self._stat_card("Топ-исполнитель")
        card_time, self.time_value, self.time_sub = self._stat_card("Время")
        for card in (card_tracks, card_artist, card_time):
            cards.addWidget(card, 1)
        self.tracks_sub.setText("за сегодня")
        self.artist_sub.setText("нет данных")
        self.time_sub.setText("за сегодня")
        today_layout.addLayout(cards)
        layout.addWidget(today)

        top_frame, top_layout = self._group("ТОП-10 треков за неделю")
        top_layout.setSpacing(2)
        top_layout.setContentsMargins(14, 12, 14, 12)
        self.top_rows: list[tuple[QWidget, ElidedLabel, QLabel]] = []
        for index in range(10):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 1, 0, 1)
            line.setSpacing(8)
            rank = QLabel(f"{index + 1}.")
            rank.setObjectName("rank")
            rank.setFixedWidth(22)
            name = ElidedLabel()
            count = QLabel("")
            count.setObjectName("topCount")
            count.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            line.addWidget(rank, 0)
            line.addWidget(name, 1)
            line.addWidget(count, 0)
            top_layout.addWidget(row)
            self.top_rows.append((row, name, count))
        self.top_empty = QLabel("Пока нет данных — послушайте трек дольше 30 секунд.")
        self.top_empty.setObjectName("empty")
        self.top_empty.setWordWrap(True)
        top_layout.addWidget(self.top_empty)
        layout.addWidget(top_frame)

        total_frame, total_layout = self._group("Всего за всё время")
        self.total_value = QLabel("0 мин")
        self.total_value.setObjectName("totalValue")
        self.total_value.setWordWrap(True)
        total_hint = QLabel("Суммарное время прослушивания с первого запуска.")
        total_hint.setObjectName("hint")
        total_layout.addWidget(self.total_value)
        total_layout.addWidget(total_hint)
        layout.addWidget(total_frame)
        layout.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self._render_stats()
        return page

    def _stat_card(self, caption: str) -> tuple[QFrame, QLabel, QLabel]:
        frame = QFrame()
        frame.setObjectName("statCard")
        frame.setMinimumHeight(106)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(2)

        cap = QLabel(caption.upper())
        cap.setObjectName("statCaption")
        value = QLabel("—")
        value.setObjectName("statValue")
        value.setWordWrap(True)
        value.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        value.setMinimumHeight(40)
        sub = QLabel("")
        sub.setObjectName("statSub")
        layout.addWidget(cap)
        layout.addWidget(value, 1)
        layout.addWidget(sub)
        return frame, value, sub

    def set_stats(self, stats: AnalyticsStats) -> None:
        """Принимает готовый снимок статистики из фонового потока."""
        self._stats = stats
        self._render_stats()

    def _render_stats(self) -> None:
        stats = self._stats
        self.tracks_value.setText(str(stats.today_plays))
        if stats.today_artist:
            self.artist_value.setText(stats.today_artist)
            plays = stats.today_artist_plays
            self.artist_sub.setText(
                f"{plays} {plural_ru(plays, 'прослушивание', 'прослушивания', 'прослушиваний')}"
            )
        else:
            self.artist_value.setText("—")
            self.artist_sub.setText("нет данных")
        self.time_value.setText(format_today(stats.today_ms))

        for index, (row, name, count) in enumerate(self.top_rows):
            if index < len(stats.week_top):
                item = stats.week_top[index]
                name.set_text(f"{item.artist} — {item.title}")
                count.setText(
                    f"прослушано {item.plays} "
                    f"{plural_ru(item.plays, 'раз', 'раза', 'раз')}"
                )
                row.show()
            else:
                row.hide()
        self.top_empty.setVisible(not stats.week_top)
        self.total_value.setText(format_total(stats.total_ms))

    def _refresh_stats(self) -> None:
        self.stats_requested.emit()

    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.stats_page:
            self.stats_requested.emit()
            self._stats_timer.start()
        else:
            self._stats_timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.tabs.currentWidget() is self.stats_page:
            self.stats_requested.emit()
            self._stats_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._stats_timer.stop()
        super().hideEvent(event)

    def _group(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("group")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        label = QLabel(title.upper())
        label.setObjectName("sectionTitle")
        layout.addWidget(label)
        return frame, layout

    def _build_appearance_group(self) -> QFrame:
        frame, layout = self._group("Внешний вид")

        row = QHBoxLayout()
        row.setSpacing(6)
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_buttons: dict[str, QPushButton] = {}
        for key, text in (("dark", "Тёмная"), ("light", "Светлая"), ("custom", "Свой цвет")):
            btn = QPushButton(text)
            btn.setObjectName("seg")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.clicked.connect(self._on_theme_clicked)
            self.theme_group.addButton(btn)
            self.theme_buttons[key] = btn
            row.addWidget(btn)
        row.addStretch(1)
        layout.addLayout(row)

        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        color_caption = QLabel("Цвет фона")
        color_caption.setObjectName("sub")
        self.color_btn = QPushButton("Выбрать…")
        self.color_btn.setObjectName("swatch")
        self.color_btn.clicked.connect(self._pick_color)
        self.hex_edit = QLineEdit()
        self.hex_edit.setMaxLength(7)
        self.hex_edit.setPlaceholderText("#101318")
        self.hex_edit.setFixedWidth(110)
        self.hex_edit.editingFinished.connect(self._on_hex_edited)
        color_row.addWidget(color_caption)
        color_row.addWidget(self.color_btn)
        color_row.addWidget(self.hex_edit)
        color_row.addStretch(1)
        layout.addLayout(color_row)

        accent_row = QHBoxLayout()
        accent_row.setSpacing(8)
        self.accent_cover_check = QCheckBox("Цвет заголовка из обложки")
        self.accent_cover_check.toggled.connect(self._emit)
        self.accent_btn = QPushButton("Акцент…")
        self.accent_btn.setObjectName("swatch")
        self.accent_btn.clicked.connect(self._pick_accent)
        self.accent_reset_btn = QPushButton("Авто")
        self.accent_reset_btn.setObjectName("ghost")
        self.accent_reset_btn.clicked.connect(self._reset_accent)
        accent_row.addWidget(self.accent_cover_check)
        accent_row.addStretch(1)
        accent_row.addWidget(self.accent_btn)
        accent_row.addWidget(self.accent_reset_btn)
        layout.addLayout(accent_row)
        return frame

    def _build_glass_group(self) -> QFrame:
        frame, layout = self._group("Прозрачность и стекло")

        row = QHBoxLayout()
        row.setSpacing(10)
        caption = QLabel("Прозрачность")
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(25, 100)
        self.opacity_slider.valueChanged.connect(self._on_slider_changed)
        self.opacity_value = QLabel("94%")
        self.opacity_value.setObjectName("value")
        self.opacity_value.setFixedWidth(44)
        self.opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(caption)
        row.addWidget(self.opacity_slider, 1)
        row.addWidget(self.opacity_value)
        layout.addLayout(row)

        self.acrylic_check = QCheckBox("Размытие фона (Acrylic, Windows 10/11)")
        self.acrylic_check.toggled.connect(self._emit)
        layout.addWidget(self.acrylic_check)
        return frame

    def _build_type_group(self) -> QFrame:
        frame, layout = self._group("Шрифт и размеры")

        row = QHBoxLayout()
        row.setSpacing(10)
        caption = QLabel("Шрифт")
        self.font_combo = QFontComboBox()
        self.font_combo.setEditable(False)
        self.font_combo.currentFontChanged.connect(self._emit)
        row.addWidget(caption)
        row.addWidget(self.font_combo, 1)
        layout.addLayout(row)
        self.title_slider, self.title_value = self._slider_row(
            layout, "Заголовок", 11, 34
        )
        self.sub_slider, self.sub_value = self._slider_row(
            layout, "Исполнитель / альбом", 8, 24
        )
        self.width_slider, self.width_value = self._slider_row(
            layout, "Ширина карточки", 320, 620, step=10, suffix="px"
        )
        return frame

    def _slider_row(
        self,
        layout: QVBoxLayout,
        caption: str,
        low: int,
        high: int,
        step: int = 1,
        suffix: str = "",
    ) -> tuple[QSlider, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(10)
        label = QLabel(caption)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setSingleStep(step)
        slider.setPageStep(step * 4)
        value = QLabel("")
        value.setObjectName("value")
        value.setFixedWidth(48)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(self._on_slider_changed)
        row.addWidget(label)
        row.addWidget(slider, 1)
        row.addWidget(value)
        layout.addLayout(row)
        return slider, value

    def _build_mode_group(self) -> QFrame:
        frame, layout = self._group("Режим отображения")

        self.taskbar_check = QCheckBox("Перенести плеер на панель задач")
        self.taskbar_check.toggled.connect(self._emit)
        layout.addWidget(self.taskbar_check)

        hint = QLabel(
            "Компактная полоска: перетаскивайте её вдоль панели задач и закрепите "
            "в удобном месте. Подчиняется автоскрытию — на паузе прячется, "
            "когда трек снова заиграет, возвращается."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return frame

    def _build_behavior_group(self) -> QFrame:
        frame, layout = self._group("Поведение")

        self.pin_check = QCheckBox("Закрепить окно (отключить перетаскивание)")
        self.pin_check.toggled.connect(self._emit)
        self.autohide_check = QCheckBox("Скрывать виджет, когда музыка на паузе")
        self.autohide_check.toggled.connect(self._emit)
        self.progress_check = QCheckBox("Показывать прогресс воспроизведения")
        self.progress_check.toggled.connect(self._emit)
        self.source_check = QCheckBox("Показывать источник (Spotify, Chrome…)")
        self.source_check.toggled.connect(self._emit)

        for widget in (self.pin_check, self.autohide_check, self.progress_check, self.source_check):
            layout.addWidget(widget)

        hint = QLabel(
            "Кнопки на карточке — предыдущий трек, пауза/продолжить, следующий. "
            "Двойной клик — пауза/продолжить, правый клик — меню, "
            "перетаскивание — левой кнопкой мыши."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return frame

    # ------------------------------------------------------------- loading
    def load_from(self, settings: Settings) -> None:
        """Заполняет контролы (без испускания changed)."""
        self._loading = True
        self._settings = settings.copy()

        self.theme_buttons.get(settings.theme, self.theme_buttons["dark"]).setChecked(True)
        self.hex_edit.setText(settings.custom_bg)
        self.opacity_slider.setValue(settings.opacity)
        self.opacity_value.setText(f"{settings.opacity}%")
        self.acrylic_check.setChecked(settings.acrylic)

        index = self.font_combo.findText(settings.font_family)
        if index >= 0:
            self.font_combo.setCurrentIndex(index)
        self.title_slider.setValue(settings.title_size)
        self.sub_slider.setValue(settings.subtitle_size)
        self.width_slider.setValue(settings.width)
        self.title_value.setText(f"{settings.title_size} px")
        self.sub_value.setText(f"{settings.subtitle_size} px")
        self.width_value.setText(f"{settings.width} px")

        self.pin_check.setChecked(settings.pinned)
        self.autohide_check.setChecked(settings.autohide)
        self.progress_check.setChecked(settings.show_progress)
        self.source_check.setChecked(settings.show_source)
        self.accent_cover_check.setChecked(settings.accent_from_cover)
        self.taskbar_check.setChecked(settings.taskbar_mode)

        custom = settings.theme == "custom"
        self.color_btn.setEnabled(custom)
        self.hex_edit.setEnabled(custom)
        self._update_swatches()
        self._style_signature = None
        self._restyle()
        self._loading = False

    def collect(self) -> Settings:
        """Собирает Settings из текущих значений контролов."""
        updated = self._settings.copy()
        for key, button in self.theme_buttons.items():
            if button.isChecked():
                updated.theme = key
                break
        hex_value = self.hex_edit.text().strip()
        if len(hex_value) == 7 and hex_value.startswith("#"):
            updated.custom_bg = hex_value
        updated.opacity = self.opacity_slider.value()
        updated.acrylic = self.acrylic_check.isChecked()
        updated.font_family = self.font_combo.currentFont().family()
        updated.title_size = self.title_slider.value()
        updated.subtitle_size = self.sub_slider.value()
        updated.width = self.width_slider.value()
        updated.pinned = self.pin_check.isChecked()
        updated.autohide = self.autohide_check.isChecked()
        updated.show_progress = self.progress_check.isChecked()
        updated.show_source = self.source_check.isChecked()
        updated.accent_from_cover = self.accent_cover_check.isChecked()
        updated.taskbar_mode = self.taskbar_check.isChecked()
        return updated.normalize()

    # -------------------------------------------------------------- events
    def _on_theme_clicked(self) -> None:
        custom = self.theme_buttons["custom"].isChecked()
        self.color_btn.setEnabled(custom)
        self.hex_edit.setEnabled(custom)
        self._emit()

    def _on_slider_changed(self, value: int) -> None:
        self.opacity_value.setText(f"{self.opacity_slider.value()}%")
        self.title_value.setText(f"{self.title_slider.value()} px")
        self.sub_value.setText(f"{self.sub_slider.value()} px")
        self.width_value.setText(f"{self.width_slider.value()} px")
        self._emit()

    def _on_hex_edited(self) -> None:
        text = self.hex_edit.text().strip()
        if len(text) == 7 and text.startswith("#"):
            color = QColor(text)
            if color.isValid():
                self._update_swatches()
                self._emit()
            else:
                self.hex_edit.setText(self._settings.custom_bg)
        else:
            self.hex_edit.setText(self._settings.custom_bg)

    def _pick_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._settings.custom_bg), self, "Цвет фона")
        if color.isValid():
            self.hex_edit.setText(color.name())
            self._settings.custom_bg = color.name()
            self._update_swatches()
            self._emit()

    def _pick_accent(self) -> None:
        current = QColor(self._settings.accent) if self._settings.accent else QColor("#7FB2FF")
        color = QColorDialog.getColor(current, self, "Акцентный цвет")
        if color.isValid():
            self._settings.accent = color.name()
            self._update_swatches()
            self._emit()

    def _reset_accent(self) -> None:
        self._settings.accent = ""
        self.accent_cover_check.setChecked(True)
        self._update_swatches()
        self._emit()

    def _update_swatches(self) -> None:
        bg = QColor(self.hex_edit.text().strip())
        if not bg.isValid():
            bg = QColor(self._settings.custom_bg)
        self.color_btn.setStyleSheet(
            f"background: {bg.name()}; color: {'#101318' if bg.lightnessF() > 0.6 else '#F3F6FB'};"
            "border-radius: 7px; padding: 6px 12px; border: 1px solid rgba(255,255,255,0.18);"
        )
        accent = QColor(self._settings.accent) if self._settings.accent else QColor("#7FB2FF")
        self.accent_btn.setStyleSheet(
            f"background: {accent.name()}; color: #0C1116; border-radius: 7px;"
            "padding: 6px 12px; font-weight: 600;"
        )

    def _emit(self, *args) -> None:
        if self._loading:
            return
        settings = self.collect()
        self._settings = settings
        signature = (settings.theme, settings.custom_bg, settings.accent, settings.font_family)
        if signature != self._style_signature:
            self._style_signature = signature
            self._restyle()
        self.changed.emit(settings)

    # ------------------------------------------------------------- styling
    def _restyle(self) -> None:
        signature = (
            self._settings.theme,
            self._settings.custom_bg,
            self._settings.accent,
            self._settings.font_family,
        )
        self._style_signature = signature
        palette = palette_for(self._settings)
        self.setStyleSheet(self._qss(palette))
        self._apply_stats_style(palette)

    def _apply_stats_style(self, palette: Palette) -> None:
        """ElidedLabel не умеет QSS — задаём шрифт и цвет вручную."""
        font = QFont(self._settings.font_family)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        for _, name, _ in getattr(self, "top_rows", ()):
            name.set_style(font, palette.fg)

    def _qss(self, palette: Palette) -> str:
        bg = palette.bg.name()
        panel = mix(palette.bg, palette.fg, 0.05).name()
        hover = mix(palette.bg, palette.fg, 0.10).name()
        hover2 = mix(palette.bg, palette.fg, 0.16).name()
        fg = palette.fg.name()
        muted = palette.fg_muted.name()
        accent = palette.accent.name()
        accent_hover = palette.accent.darker(110).name()
        accent_fg = "#0B0F14" if palette.accent.lightnessF() > 0.55 else "#FFFFFF"
        border = f"rgba({palette.fg.red()},{palette.fg.green()},{palette.fg.blue()},0.12)"
        font = self._settings.font_family.replace('"', "")
        return f"""
        QDialog {{ background: {bg}; }}
        QWidget {{ color: {fg}; font-family: "{font}"; font-size: 13px; }}
        QLabel {{ background: transparent; }}
        QLabel#h1 {{ font-size: 21px; font-weight: 700; }}
        QLabel#sub {{ color: {muted}; font-size: 12px; }}
        QLabel#sectionTitle {{ color: {muted}; font-size: 10px; font-weight: 700; letter-spacing: 1.4px; }}
        QLabel#value {{ color: {muted}; font-size: 12px; }}
        QLabel#hint {{ color: {muted}; font-size: 11px; }}
        QLabel#empty {{ color: {muted}; font-size: 11px; }}
        QTabWidget {{ background: transparent; }}
        QTabWidget::pane {{ border: none; margin-top: 6px; }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{
            background: transparent;
            color: {muted};
            padding: 8px 18px;
            margin-right: 4px;
            border-radius: 8px;
            font-size: 12px;
            font-weight: 600;
        }}
        QTabBar::tab:selected {{ background: {hover2}; color: {fg}; }}
        QTabBar::tab:hover:!selected {{ background: {hover}; color: {fg}; }}
        QWidget#statsPage {{ background: transparent; }}
        QFrame#statCard {{ background: {panel}; border: 1px solid {border}; border-radius: 10px; }}
        QLabel#statCaption {{ color: {muted}; font-size: 9px; font-weight: 700; letter-spacing: 0.8px; }}
        QLabel#statValue {{ font-size: 19px; font-weight: 700; }}
        QLabel#statSub {{ color: {muted}; font-size: 10px; }}
        QLabel#rank {{ color: {muted}; font-size: 11px; font-weight: 700; }}
        QLabel#topCount {{ color: {muted}; font-size: 11px; }}
        QLabel#totalValue {{ font-size: 24px; font-weight: 700; }}
        QFrame#group {{ background: {panel}; border: 1px solid {border}; border-radius: 12px; }}
        QScrollArea {{ background: transparent; border: none; }}
        QScrollArea > QWidget > QWidget {{ background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {hover2}; border-radius: 4px; min-height: 24px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
        QPushButton {{ background: {hover}; color: {fg}; border: none; border-radius: 8px; padding: 8px 14px; font-size: 12px; }}
        QPushButton:hover {{ background: {hover2}; }}
        QPushButton#seg {{ padding: 7px 16px; }}
        QPushButton#seg:checked {{ background: {accent}; color: {accent_fg}; font-weight: 600; }}
        QPushButton#primary {{ background: {accent}; color: {accent_fg}; font-weight: 600; padding: 9px 22px; }}
        QPushButton#primary:hover {{ background: {accent_hover}; }}
        QPushButton#ghost {{ background: transparent; color: {muted}; }}
        QPushButton#ghost:hover {{ background: {hover}; color: {fg}; }}
        QPushButton:disabled {{ color: {muted}; background: transparent; border: 1px dashed {border}; }}
        QCheckBox {{ color: {fg}; spacing: 9px; font-size: 12px; }}
        QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {border}; background: {hover}; }}
        QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
        QSlider::groove:horizontal {{ height: 4px; background: {hover2}; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; background: {fg}; }}
        QSlider::handle:horizontal:hover {{ background: {accent}; }}
        QLineEdit, QComboBox {{ background: {hover}; color: {fg}; border: 1px solid {border}; border-radius: 7px; padding: 6px 9px; font-size: 12px; }}
        QLineEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
        QComboBox QAbstractItemView {{ background: {panel}; color: {fg}; border: 1px solid {border}; selection-background-color: {accent}; selection-color: {accent_fg}; }}
        QToolTip {{ background: {panel}; color: {fg}; border: 1px solid {border}; padding: 4px; }}
        """
