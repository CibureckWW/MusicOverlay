"""Генерирует assets/icon.ico для сборки exe (нужен Qt, но окно не открывается)."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.icons import draw_logo  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv[:1])  # noqa: F841 — нужен для QPixmap
    assets = os.path.join(ROOT, "assets")
    os.makedirs(assets, exist_ok=True)

    png_path = os.path.join(assets, "icon.png")
    ico_path = os.path.join(assets, "icon.ico")

    pixmap = draw_logo(256)
    pixmap.save(png_path, "PNG")
    ok = pixmap.toImage().save(ico_path, "ICO")
    print("icon.png:", os.path.exists(png_path))
    print("icon.ico:", ok, ico_path)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
