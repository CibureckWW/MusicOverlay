"""Рендер карточки в PNG без показа окна на экране (проверка вёрстки).

Запуск:  .venv\\Scripts\\python tools\\preview.py [--light] [--glass] [--taskbar]
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import Settings  # noqa: E402
from app.demo import DemoMediaWorker  # noqa: E402
from app.overlay import OverlayWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv[:1])

    settings = Settings()
    if "--light" in sys.argv:
        settings.theme = "light"
    if "--glass" in sys.argv:
        settings.acrylic = True
    if "--taskbar" in sys.argv:
        settings.taskbar_mode = True

    window = OverlayWindow(settings)
    provider = DemoMediaWorker()
    provider.updated.connect(window.set_media)
    provider._tick()

    window.show()
    app.processEvents()
    app.processEvents()

    suffix = ""
    if settings.theme == "light":
        suffix += "_light"
    if settings.acrylic:
        suffix += "_glass"
    if settings.taskbar_mode:
        suffix += "_taskbar"
    out = os.path.join(ROOT, "assets", f"preview{suffix}.png")
    ok = window.grab().save(out, "PNG")
    print("saved:", out, ok, window.size().width(), "x", window.size().height())
    window.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
