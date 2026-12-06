"""Быстрый смоук-тест логики: пауза -> автоскрытие -> возврат при воспроизведении."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.main import AppController  # noqa: E402

state: dict[str, object] = {}


def main() -> int:
    app = QApplication(sys.argv[:1])
    controller = AppController(app, demo=True)
    controller.settings.autohide = True
    controller.start()

    def pause() -> None:
        controller.worker.send_command("toggle")
        state["paused_at"] = "ok"

    def check_hidden() -> None:
        state["hidden_visible"] = controller.overlay.isVisible()
        state["track"] = controller.current.title
        controller.worker.send_command("toggle")  # снова play

    def check_shown() -> None:
        state["shown_visible"] = controller.overlay.isVisible()
        print(state)
        controller.quit()

    QTimer.singleShot(1500, pause)
    QTimer.singleShot(7000, check_hidden)
    QTimer.singleShot(9500, check_shown)
    app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
