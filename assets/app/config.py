"""Пользовательские настройки: dataclass + чтение/запись JSON в %APPDATA%."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, fields, replace
from typing import Any

APP_NAME = "MusicOverlay"

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{6})$")


def appdata_dir() -> str:
    """Папка приложения в профиле пользователя (создаётся при необходимости)."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = os.path.expanduser("~")
    return path


CONFIG_PATH = os.path.join(appdata_dir(), "settings.json")
LOG_PATH = os.path.join(appdata_dir(), "MusicOverlay.log")
# История прослушиваний. Переменная окружения — только для тестов/превью,
# чтобы не трогать реальную статистику.
ANALYTICS_PATH = os.environ.get("MUSICOVERLAY_ANALYTICS_DB") or os.path.join(
    appdata_dir(), "music_analytics.db"
)


@dataclass
class Settings:
    """Все настраиваемые параметры виджета."""

    theme: str = "dark"                 # dark | light | custom
    custom_bg: str = "#101318"          # цвет фона для theme="custom"
    accent: str = ""                    # свой акцентный цвет ("" = авто)
    accent_from_cover: bool = True      # брать акцент из обложки
    opacity: int = 94                   # прозрачность карточки, 25..100 %
    font_family: str = "Segoe UI"
    title_size: int = 18                # px
    subtitle_size: int = 13             # px
    pinned: bool = False                # запрет перетаскивания
    autohide: bool = True               # прятать на паузе
    show_progress: bool = True          # полоска прогресса
    show_source: bool = True            # подпись источника (Spotify/Chrome)
    acrylic: bool = False               # размытие фона (Windows 10/11)
    width: int = 420                    # ширина карточки, px
    pos: list[int] | None = None        # последняя позиция окна
    taskbar_mode: bool = False          # компактная полоска на панели задач
    taskbar_offset: int | None = None   # сдвиг вдоль панели задач (None = авто)
    taskbar_screen: str = ""            # монитор, на котором закреплена полоска

    # ------------------------------------------------------------------ utils
    def copy(self) -> "Settings":
        return replace(self)

    def normalize(self) -> "Settings":
        """Приводит значения к допустимым диапазонам."""
        if self.theme not in ("dark", "light", "custom"):
            self.theme = "dark"
        if not isinstance(self.custom_bg, str) or not _HEX_RE.match(self.custom_bg):
            self.custom_bg = "#101318"
        if self.accent and not _HEX_RE.match(self.accent):
            self.accent = ""
        self.opacity = _clamp_int(self.opacity, 25, 100, 94)
        self.title_size = _clamp_int(self.title_size, 11, 34, 18)
        self.subtitle_size = _clamp_int(self.subtitle_size, 8, 24, 13)
        self.width = _clamp_int(self.width, 320, 620, 420)
        if not self.font_family:
            self.font_family = "Segoe UI"
        if self.pos is not None:
            try:
                x, y = int(self.pos[0]), int(self.pos[1])
                self.pos = [x, y]
            except (TypeError, ValueError, IndexError):
                self.pos = None
        if self.taskbar_offset is not None:
            try:
                self.taskbar_offset = max(-100_000, min(100_000, int(self.taskbar_offset)))
            except (TypeError, ValueError):
                self.taskbar_offset = None
        if not isinstance(self.taskbar_screen, str):
            self.taskbar_screen = ""
        self.taskbar_screen = self.taskbar_screen.strip()[:64]
        return self

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    # ------------------------------------------------------------------- i/o
    @classmethod
    def load(cls) -> "Settings":
        raw: dict[str, Any] = {}
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raw = {}
        except (OSError, ValueError):
            raw = {}

        settings = cls()
        defaults = cls()
        for f in fields(cls):
            if f.name not in raw:
                continue
            value = raw[f.name]
            default = getattr(defaults, f.name)
            try:
                if default is None:
                    # Необязательные поля (pos, taskbar_offset): значение
                    # проверяется в normalize(), чтобы не путать их между собой.
                    setattr(settings, f.name, value)
                elif isinstance(default, bool):
                    setattr(settings, f.name, bool(value))
                elif isinstance(default, int):
                    setattr(settings, f.name, int(value))
                else:
                    setattr(settings, f.name, str(value))
            except (TypeError, ValueError):
                continue
        return settings.normalize()

    def save(self) -> None:
        """Атомарная запись, чтобы не потерять настройки при сбое."""
        tmp = CONFIG_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_PATH)
        except OSError:
            pass


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return fallback
