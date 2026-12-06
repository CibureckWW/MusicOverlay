"""Панель задач Windows: где она находится и как держать над ней окно.

Виджет не встраивается в чужой процесс: компактная полоска — обычное
topmost-окно, которое аккуратно ложится в полосу панели задач. Такой способ
одинаково работает на Windows 10 и 11, с разным DPI, несколькими мониторами
и вертикальной панелью — в отличие от SetParent в Shell_TrayWnd, который
ломает ввод и обрезает окно.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from dataclasses import dataclass

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QScreen

_IS_WINDOWS = sys.platform == "win32"

ABM_GETSTATE = 0x00000004
ABM_GETTASKBARPOS = 0x00000005
ABS_AUTOHIDE = 0x00000001
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1


class _AppBarData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uCallbackMessage", wt.UINT),
        ("uEdge", wt.UINT),
        ("rc", wt.RECT),
        ("lParam", wt.LPARAM),
    ]


@dataclass(frozen=True)
class TaskbarBand:
    """Полоса панели задач на конкретном мониторе."""

    rect: QRect
    edge: str  # bottom | top | left | right
    autohide: bool = False

    @property
    def horizontal(self) -> bool:
        return self.edge in ("bottom", "top")

    @property
    def thickness(self) -> int:
        return self.rect.height() if self.horizontal else self.rect.width()


def _user32():
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.user32
    except Exception:  # pragma: no cover
        return None


def _shell32():
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.shell32
    except Exception:  # pragma: no cover
        return None


def _appbar_message(message: int) -> tuple[int, str | None, QRect | None]:
    """Возвращает (state, edge, физический rect) от shell32."""
    shell32 = _shell32()
    if shell32 is None:
        return 0, None, None
    data = _AppBarData()
    data.cbSize = ctypes.sizeof(_AppBarData)
    try:
        result = shell32.SHAppBarMessage(message, ctypes.byref(data))
    except Exception:  # pragma: no cover
        return 0, None, None

    edges = {0: "left", 1: "top", 2: "right", 3: "bottom"}
    edge = edges.get(int(data.uEdge))
    rect = QRect(
        int(data.rc.left),
        int(data.rc.top),
        int(data.rc.right - data.rc.left),
        int(data.rc.bottom - data.rc.top),
    )
    return int(result), edge, rect


def _system_state() -> tuple[bool, str | None, QRect | None]:
    state, edge, rect = _appbar_message(ABM_GETSTATE)
    _, pos_edge, pos_rect = _appbar_message(ABM_GETTASKBARPOS)
    autohide = bool(state & ABS_AUTOHIDE)
    return autohide, (pos_edge or edge), pos_rect


def _is_primary(screen: QScreen) -> bool:
    primary = QGuiApplication.primaryScreen()
    if primary is None:
        return False
    if screen is primary:
        return True
    try:
        return screen.name() == primary.name()
    except Exception:  # pragma: no cover
        return False


def _primary_taskbar(screen: QScreen) -> tuple[bool, str | None, int]:
    """Автоскрытие, край и толщина панели в логических пикселях Qt."""
    user32 = _user32()
    autohide, edge, rect = _system_state()
    thickness = 0
    if _is_primary(screen):
        try:
            hwnd = user32.FindWindowW("Shell_TrayWnd", None) if user32 else 0
            if hwnd:
                phys = wt.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(phys))
                width = int(phys.right - phys.left)
                height = int(phys.bottom - phys.top)
                dpr = screen.devicePixelRatio() or 1.0
                size = height if (edge in ("bottom", "top") or height < width) else width
                if size > 2:
                    thickness = int(round(size / dpr))
        except Exception:  # pragma: no cover
            thickness = 0
        if thickness <= 0 and rect is not None and not rect.isEmpty():
            dpr = screen.devicePixelRatio() or 1.0
            size = rect.height() if edge in ("bottom", "top") else rect.width()
            if size > 2:
                thickness = int(round(size / dpr))
    return autohide, edge, thickness


def tray_reserve(screen: QScreen, band: TaskbarBand | None = None) -> int:
    """Сколько места справа занимает область уведомлений (часы, трей)."""
    if band is not None and not band.horizontal:
        return 0
    user32 = _user32()
    if user32 is not None and _is_primary(screen):
        try:
            tray = user32.FindWindowW("Shell_TrayWnd", None)
            notify = user32.FindWindowExW(tray, 0, "TrayNotifyWnd", None) if tray else 0
            if notify:
                rect = wt.RECT()
                user32.GetWindowRect(notify, ctypes.byref(rect))
                width = int(rect.right - rect.left)
                dpr = screen.devicePixelRatio() or 1.0
                value = int(round(width / dpr))
                if 80 <= value <= 420:
                    return value
        except Exception:  # pragma: no cover
            pass
    width = screen.geometry().width() if screen is not None else 1280
    return max(150, min(260, int(width * 0.18)))


def find_taskbar(screen: QScreen | None) -> TaskbarBand | None:
    """Полоса панели задач для экрана: сначала work area, затем Win32."""
    if screen is None:
        return None
    geo = screen.geometry()
    work = screen.availableGeometry()
    edge: str | None = None
    thickness = 0

    if work.bottom() < geo.bottom() - 2:
        edge = "bottom"
        thickness = geo.bottom() - work.bottom()
    elif work.top() > geo.top() + 2:
        edge = "top"
        thickness = work.top() - geo.top()
    elif work.left() > geo.left() + 2:
        edge = "left"
        thickness = work.left() - geo.left()
    elif work.right() < geo.right() - 2:
        edge = "right"
        thickness = geo.right() - work.right()

    autohide, system_edge, primary_thickness = _primary_taskbar(screen)
    if edge is None:
        # Автоскрытие: рабочая область равна экрану. Берём край из shell32.
        edge = system_edge or "bottom"
        thickness = primary_thickness or 40
    thickness = max(24, min(96, int(thickness)))

    if edge == "bottom":
        rect = QRect(geo.left(), geo.bottom() - thickness + 1, geo.width(), thickness)
    elif edge == "top":
        rect = QRect(geo.left(), geo.top(), geo.width(), thickness)
    elif edge == "left":
        rect = QRect(geo.left(), geo.top(), thickness, geo.height())
    else:
        rect = QRect(geo.right() - thickness + 1, geo.top(), thickness, geo.height())

    return TaskbarBand(rect=rect, edge=edge, autohide=autohide)


def raise_over_taskbar(hwnd: int) -> None:
    """Поднимает окно над панелью задач, не забирая фокус."""
    user32 = _user32()
    if user32 is None or not hwnd:
        return
    try:
        user32.SetWindowPos(
            wt.HWND(int(hwnd)),
            wt.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception:  # pragma: no cover
        pass
