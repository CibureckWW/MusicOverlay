"""Минимальные обёртки над Win32: акриловое размытие (Acrylic) и скругление окна.

Используется недокументированное, но стабильное `SetWindowCompositionAttribute`
(тот же приём, что в проводнике Windows). Все вызовы обёрнуты в try/except:
на системах, где API недоступен, виджет просто остаётся полупрозрачным.
"""

from __future__ import annotations

import ctypes
import sys

_IS_WINDOWS = sys.platform == "win32"

ACCENT_DISABLED = 0
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
WCA_ACCENT_POLICY = 19


class _AccentPolicy(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class _WindowCompositionAttributeData(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def _user32():
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.user32
    except Exception:  # pragma: no cover
        return None


def _gdi32():
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.gdi32
    except Exception:  # pragma: no cover
        return None


def _set_accent(hwnd: int, state: int, gradient: int) -> None:
    user32 = _user32()
    if user32 is None or not hwnd:
        return
    policy = _AccentPolicy(state, 2, gradient, 0)
    data = _WindowCompositionAttributeData(
        WCA_ACCENT_POLICY,
        ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p),
        ctypes.sizeof(policy),
    )
    try:
        user32.SetWindowCompositionAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_WindowCompositionAttributeData),
        ]
        user32.SetWindowCompositionAttribute.restype = ctypes.c_int
        user32.SetWindowCompositionAttribute(
            ctypes.c_void_p(hwnd), ctypes.byref(data)
        )
    except Exception:  # pragma: no cover
        pass


def apply_acrylic(hwnd: int, rgb: tuple[int, int, int], alpha: int = 150) -> None:
    """Включает размытие фона с тонировкой цвета rgb."""
    red, green, blue = (max(0, min(255, int(v))) for v in rgb)
    alpha = max(0, min(255, int(alpha)))
    # Формат GradientColor — AABBGGRR.
    gradient = (alpha << 24) | (blue << 16) | (green << 8) | red
    _set_accent(hwnd, ACCENT_ENABLE_ACRYLICBLURBEHIND, gradient)


def disable_acrylic(hwnd: int) -> None:
    _set_accent(hwnd, ACCENT_DISABLED, 0)


def apply_round_region(hwnd: int, width: int, height: int, radius: int) -> None:
    """Обрезает окно по скруглённому прямоугольнику (для акрила)."""
    user32, gdi32 = _user32(), _gdi32()
    if user32 is None or gdi32 is None or not hwnd:
        return
    if width <= 0 or height <= 0:
        return
    try:
        region = gdi32.CreateRoundRectRgn(
            0, 0, int(width) + 1, int(height) + 1, int(radius) * 2, int(radius) * 2
        )
        if region:
            # Регион переходит во владение системы — удалять вручную не нужно.
            user32.SetWindowRgn(ctypes.c_void_p(hwnd), region, True)
    except Exception:  # pragma: no cover
        pass


def clear_region(hwnd: int) -> None:
    user32 = _user32()
    if user32 is None or not hwnd:
        return
    try:
        user32.SetWindowRgn(ctypes.c_void_p(hwnd), None, True)
    except Exception:  # pragma: no cover
        pass
