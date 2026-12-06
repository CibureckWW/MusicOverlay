"""Контроллер приложения: трей, связка медиа-потока и оверлея, автоскрытие."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .analytics import AnalyticsStats, AnalyticsWorker
from .config import LOG_PATH, Settings
from .demo import DemoMediaWorker
from .icons import app_icon, tray_icon
from .media import MediaInfo, MediaWorker
from .overlay import OverlayWindow
from .settings_dialog import SettingsDialog

log = logging.getLogger(__name__)


def setup_logging() -> None:
    handler = RotatingFileHandler(
        LOG_PATH, maxBytes=512_000, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


class AppController(QObject):
    """Связывает источник медиаданных, оверлей, трей и настройки."""

    def __init__(self, app: QApplication, demo: bool = False) -> None:
        super().__init__()
        self.app = app
        self.settings = Settings.load()
        self.current = MediaInfo()
        self._manual_hidden = False
        self._last_key: str | None = None
        self._server: QLocalServer | None = None

        self.overlay = OverlayWindow(self.settings)
        self.overlay.setWindowIcon(app_icon())

        # История и статистика — в своём потоке, чтобы диск не тормозил анимации.
        self._stats = AnalyticsStats()
        self.analytics = AnalyticsWorker(parent=self)
        self.analytics.stats_ready.connect(self._on_stats)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._save_settings)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(2500)
        self._hide_timer.timeout.connect(self._maybe_hide)

        self.dialog: SettingsDialog | None = None
        self.worker: MediaWorker | DemoMediaWorker = (
            DemoMediaWorker() if demo else MediaWorker()
        )
        self.worker.updated.connect(self._on_media)

        self._build_tray()

        self.overlay.settings_requested.connect(self.open_settings)
        self.overlay.quit_requested.connect(self.quit)
        self.overlay.toggle_play_requested.connect(self._toggle_play)
        self.overlay.previous_requested.connect(self._previous_track)
        self.overlay.next_requested.connect(self._next_track)
        self.overlay.repeat_requested.connect(self._cycle_repeat)
        self.overlay.settings_changed.connect(self._on_overlay_settings)
        self.overlay.position_changed.connect(self._on_position_changed)
        self.overlay.taskbar_position_changed.connect(self._on_taskbar_position_changed)
        self.overlay.hide_requested.connect(self._hide_widget)
        self.overlay.seek_requested.connect(self._seek)

        self.app.aboutToQuit.connect(self._save_settings)

    # --------------------------------------------------------------- start
    def start(self) -> None:
        if self.tray.isSystemTrayAvailable():
            self.tray.show()
        self.worker.start()
        self.analytics.start()
        self.overlay.fade_in()
        self._sync_tray()
        QTimer.singleShot(4500, self._first_run_hint)

    def _first_run_hint(self) -> None:
        """Если музыки нет, объясняем через трей, куда делся виджет."""
        if self.current.has_session or not self.tray.isSystemTrayAvailable():
            return
        self.tray.showMessage(
            "MusicOverlay",
            "Виджет запущен и ждёт музыку. Включите трек в плеере или браузере — "
            "карточка появится сама. Настройки — в меню этой иконки.",
            tray_icon(),
            6000,
        )

    def attach_server(self, server: QLocalServer) -> None:
        self._server = server

    def external_show(self) -> None:
        """Второй экземпляр попросил показать виджет."""
        if self._server is not None:
            while self._server.hasPendingConnections():
                socket = self._server.nextPendingConnection()
                if socket is not None:
                    socket.readAll()
                    socket.disconnectFromServer()
        self._manual_hidden = False
        self.overlay.fade_in()
        self.overlay.raise_()
        self._sync_tray()

    # ----------------------------------------------------------------- tray
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(tray_icon(), self)
        self.tray.setToolTip("MusicOverlay")

        menu = QMenu()
        self.act_toggle = menu.addAction("Скрыть виджет")
        self.act_toggle.triggered.connect(self._toggle_visibility)

        self.act_settings = menu.addAction("Настройки…")
        self.act_settings.triggered.connect(self.open_settings)

        self.act_taskbar = menu.addAction("Перенести на панель задач")
        self.act_taskbar.triggered.connect(self._toggle_taskbar)

        menu.addSeparator()

        self.act_pin = menu.addAction("Закрепить на месте")
        self.act_pin.setCheckable(True)
        self.act_pin.triggered.connect(self._toggle_pin)

        self.act_autohide = menu.addAction("Скрывать на паузе")
        self.act_autohide.setCheckable(True)
        self.act_autohide.triggered.connect(self._toggle_autohide)

        menu.addSeparator()
        act_quit = menu.addAction("Выход")
        act_quit.triggered.connect(self.quit)

        self._tray_menu = menu  # держим ссылку, иначе меню соберёт GC
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self._manual_hidden = False
            self.overlay.fade_in()
            self.overlay.raise_()
            self._sync_tray()

    def _sync_tray(self) -> None:
        visible = self.overlay.isVisible()
        self.act_toggle.setText("Скрыть виджет" if visible else "Показать виджет")
        compact = self.settings.taskbar_mode
        self.act_taskbar.setText(
            "Вернуть на рабочий стол" if compact else "Перенести на панель задач"
        )
        self.act_pin.setText(self.overlay.pin_action_text())
        for action, value in (
            (self.act_pin, self.settings.pinned),
            (self.act_autohide, self.settings.autohide),
        ):
            action.blockSignals(True)
            action.setChecked(value)
            action.blockSignals(False)

    def _toggle_visibility(self) -> None:
        if self.overlay.isVisible():
            self._hide_widget()
        else:
            self._manual_hidden = False
            self.overlay.fade_in()
            QTimer.singleShot(260, self._sync_tray)

    def _hide_widget(self) -> None:
        """Ручное скрытие: медиа-обновления не должны возвращать виджет."""
        self._manual_hidden = True
        self.overlay.fade_out()
        QTimer.singleShot(260, self._sync_tray)

    def _toggle_pin(self) -> None:
        updated = self.settings.copy()
        updated.pinned = not updated.pinned
        self._apply_settings(updated)

    def _toggle_autohide(self) -> None:
        updated = self.settings.copy()
        updated.autohide = not updated.autohide
        self._apply_settings(updated)

    def _toggle_taskbar(self) -> None:
        """Переключает большую карточку и компактную полоску на панели задач."""
        updated = self.settings.copy()
        updated.taskbar_mode = not updated.taskbar_mode
        if updated.taskbar_mode:
            screen = self.overlay.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                updated.taskbar_screen = screen.name()
        self._apply_settings(updated)
        self._manual_hidden = False
        self.overlay.fade_in()
        self.overlay.raise_()
        self._sync_tray()

    # --------------------------------------------------------------- медиа
    def _on_media(self, info: MediaInfo) -> None:
        previous_key = self._last_key
        self._last_key = info.key if info.has_session else None
        if info.has_session and info.key != previous_key:
            self._manual_hidden = False

        self.current = info
        self.overlay.set_media(info)
        self.analytics.update_state(info)
        self._update_tooltip(info)

        playing = info.has_session and info.is_playing
        if not self.settings.autohide or playing:
            self._hide_timer.stop()
            if not self._manual_hidden:
                self.overlay.fade_in()
            self._sync_tray()
        elif self.overlay.isVisible() and not self._hide_timer.isActive():
            self._hide_timer.start()

    def _maybe_hide(self) -> None:
        if not self.settings.autohide:
            return
        if self.current.has_session and self.current.is_playing:
            return
        if self.overlay.underMouse():
            self._hide_timer.start()
            return
        if self.dialog is not None and self.dialog.isVisible():
            self._hide_timer.start()
            return
        self.overlay.fade_out()
        QTimer.singleShot(260, self._sync_tray)

    def _update_tooltip(self, info: MediaInfo) -> None:
        if info.has_session and (info.title or info.artist):
            text = f"{info.artist} — {info.title}".strip(" —")
        else:
            text = "Ничего не играет"
        self.tray.setToolTip(f"MusicOverlay\n{text}")

    def _toggle_play(self) -> None:
        self.worker.send_command("toggle")

    def _seek(self, position_ms: int) -> None:
        self.worker.send_command("seek", max(0, int(position_ms)))

    def _previous_track(self) -> None:
        self.worker.send_command("prev")

    def _next_track(self) -> None:
        self.worker.send_command("next")

    def _cycle_repeat(self) -> None:
        self.worker.send_command("repeat")

    def _on_stats(self, stats: AnalyticsStats) -> None:
        self._stats = stats
        if self.dialog is not None:
            self.dialog.set_stats(stats)

    # ----------------------------------------------------------- настройки
    def open_settings(self) -> None:
        if self.dialog is None:
            self.dialog = SettingsDialog(self.settings)
            self.dialog.setWindowIcon(app_icon())
            self.dialog.changed.connect(self._on_dialog_settings)
            self.dialog.reset_position_requested.connect(self._reset_position)
            self.dialog.show_widget_requested.connect(self._force_show)
            self.dialog.stats_requested.connect(self.analytics.request_stats)
            self.dialog.set_stats(self._stats)
        else:
            self.dialog.load_from(self.settings)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        self.analytics.request_stats()

    def _on_dialog_settings(self, settings: Settings) -> None:
        if settings.taskbar_mode and not self.settings.taskbar_mode:
            screen = self.overlay.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                settings.taskbar_screen = screen.name()
        self._apply_settings(settings)

    def _on_overlay_settings(self, settings: Settings) -> None:
        self._apply_settings(settings)
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.load_from(settings)

    def _apply_settings(self, settings: Settings) -> None:
        self.settings = settings
        self.overlay.apply_settings(settings)
        self._save_timer.start()
        self._sync_tray()

    def _on_position_changed(self, position) -> None:
        self.settings.pos = list(position) if position else None
        self._save_timer.start()

    def _on_taskbar_position_changed(self, offset) -> None:
        self.settings.taskbar_offset = int(offset) if offset is not None else None
        self._save_timer.start()

    def _reset_position(self) -> None:
        self.overlay.reset_position()
        self._save_timer.start()

    def _force_show(self) -> None:
        self._manual_hidden = False
        self.overlay.fade_in()
        self.overlay.raise_()
        self._sync_tray()

    def _save_settings(self) -> None:
        try:
            self.settings.save()
        except Exception as exc:  # pragma: no cover
            log.debug("save failed: %s", exc)

    # ----------------------------------------------------------------- quit
    def quit(self) -> None:
        self._save_timer.stop()
        self._save_settings()
        try:
            self.worker.stop()
        except Exception:
            pass
        if isinstance(self.worker, MediaWorker):
            try:
                self.worker.wait(2500)
            except Exception:
                pass
        if self.dialog is not None:
            self.dialog.close()
        try:
            self.analytics.stop()
            self.analytics.wait(2500)
        except Exception:
            pass
        self.tray.hide()
        self.app.quit()


def _acquire_single_instance(key: str) -> QLocalServer | None:
    socket = QLocalSocket()
    socket.connectToServer(key)
    if socket.waitForConnected(250):
        socket.write(b"show")
        socket.flush()
        socket.waitForBytesWritten(250)
        socket.disconnectFromServer()
        return None
    QLocalServer.removeServer(key)
    server = QLocalServer()
    if not server.listen(key):
        return None
    return server


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    demo = "--demo" in argv
    setup_logging()

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MusicOverlay.App")
        except Exception:
            pass

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv)
    app.setApplicationName("MusicOverlay")
    app.setApplicationDisplayName("MusicOverlay")
    app.setOrganizationName("MusicOverlay")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())

    server = _acquire_single_instance("MusicOverlay-" + os.environ.get("USERNAME", "user"))
    if server is None:
        log.info("Второй экземпляр не нужен — приложение уже запущено.")
        return 0

    controller = AppController(app, demo=demo)
    controller.attach_server(server)
    server.newConnection.connect(controller.external_show)
    controller.start()

    log.info("MusicOverlay запущен (demo=%s)", demo)
    return app.exec()
