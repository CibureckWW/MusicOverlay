"""Цветовые схемы: тёмная, светлая, кастомная + извлечение акцента из обложки."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from .config import Settings

DARK_BG = "#101318"
DARK_FG = "#F3F6FB"
DARK_MUTED = "#98A3B3"
DARK_ACCENT = "#7FB2FF"

LIGHT_BG = "#FFFFFF"
LIGHT_FG = "#12151B"
LIGHT_MUTED = "#7E8797"
LIGHT_ACCENT = "#0B5FD3"


@dataclass(frozen=True)
class Palette:
    """Готовая палитра для отрисовки карточки и диалога настроек."""

    bg: QColor
    fg: QColor
    fg_muted: QColor
    accent: QColor
    border: QColor
    track: QColor
    is_dark: bool


def mix(first: QColor, second: QColor, ratio: float) -> QColor:
    """Смешивание двух цветов (ratio=0 -> first, 1 -> second)."""
    ratio = max(0.0, min(1.0, ratio))
    return QColor(
        round(first.red() * (1 - ratio) + second.red() * ratio),
        round(first.green() * (1 - ratio) + second.green() * ratio),
        round(first.blue() * (1 - ratio) + second.blue() * ratio),
        round(first.alpha() * (1 - ratio) + second.alpha() * ratio),
    )


def luma(color: QColor) -> float:
    """Относительная яркость 0..1 (для выбора светлого/тёмного текста)."""
    return 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()


def _fit_accent(color: QColor, is_dark: bool) -> QColor:
    """Подгоняет цвет под читаемый контраст на тёмном/светлом фоне."""
    hue, sat, light, _ = color.getHslF()
    if hue < 0:
        hue = 0.58
    sat = max(sat, 0.45)
    if is_dark:
        light = min(max(light, 0.58), 0.78)
    else:
        light = min(max(light, 0.30), 0.46)
    return QColor.fromHslF(hue, sat, light, 1.0)


def accent_from_image(image: QImage | None) -> QColor | None:
    """Ищет самый «сочный» цвет обложки — им подсвечивается заголовок трека."""
    if image is None or image.isNull():
        return None
    try:
        small = image.scaled(
            32, 32,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGB32)
    except Exception:
        return None

    candidates: list[tuple[float, QColor]] = []
    for y in range(small.height()):
        for x in range(small.width()):
            color = small.pixelColor(x, y)
            _, sat, light, _ = color.getHslF()
            if sat < 0.20 or light < 0.12 or light > 0.92:
                continue
            score = sat * 0.7 + (1.0 - abs(light - 0.55) * 2.0) * 0.3
            candidates.append((score, color))
    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    top = candidates[: max(3, len(candidates) // 12)]
    red = sum(c.red() for _, c in top) / len(top)
    green = sum(c.green() for _, c in top) / len(top)
    blue = sum(c.blue() for _, c in top) / len(top)
    return QColor(int(red), int(green), int(blue))


def palette_for(settings: Settings, cover_accent: QColor | None = None) -> Palette:
    """Собирает палитру из настроек и (опционально) цвета обложки."""
    is_dark = True
    if settings.theme == "light":
        base = QColor(LIGHT_BG)
        is_dark = False
        default_accent = QColor(LIGHT_ACCENT)
    elif settings.theme == "custom":
        base = QColor(settings.custom_bg)
        if not base.isValid():
            base = QColor(DARK_BG)
        is_dark = luma(base) < 0.55
        default_accent = QColor(DARK_ACCENT if is_dark else LIGHT_ACCENT)
    else:
        base = QColor(DARK_BG)
        default_accent = QColor(DARK_ACCENT)

    if is_dark:
        fg = QColor(DARK_FG)
        muted = QColor(DARK_MUTED)
        border = QColor(255, 255, 255, 30)
        track = QColor(255, 255, 255, 38)
    else:
        fg = QColor(LIGHT_FG)
        muted = QColor(LIGHT_MUTED)
        border = QColor(15, 20, 30, 26)
        track = QColor(15, 20, 30, 30)

    accent: QColor | None = None
    if settings.accent:
        candidate = QColor(settings.accent)
        if candidate.isValid():
            accent = _fit_accent(candidate, is_dark)
    if accent is None and settings.accent_from_cover and cover_accent is not None:
        accent = _fit_accent(cover_accent, is_dark)
    if accent is None:
        accent = default_accent

    return Palette(
        bg=base,
        fg=fg,
        fg_muted=muted,
        accent=accent,
        border=border,
        track=track,
        is_dark=is_dark,
    )
