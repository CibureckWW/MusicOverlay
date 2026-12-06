"""Получение медиаданных из Windows (SMTC / GlobalSystemMediaTransportControls).

Работает в отдельном QThread со своим asyncio-loop: winsdk требует корутины,
а Qt — свой event loop, поэтому потоки разделены и общаются сигналами.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

log = logging.getLogger(__name__)

try:  # режим повтора: NONE / LIST / TRACK
    from winsdk.windows.media import MediaPlaybackAutoRepeatMode as _RepeatMode
except Exception:  # pragma: no cover - зависит от версии пакета
    try:
        from winrt.windows.media import MediaPlaybackAutoRepeatMode as _RepeatMode  # type: ignore[no-redef]
    except Exception:
        _RepeatMode = None  # type: ignore[assignment]

try:  # pywinrt: новые пакеты winrt-* дают `winrt...`, winsdk — `winsdk...`
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as _SessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PlaybackStatus,
        )
        from winrt.windows.storage.streams import DataReader as _DataReader
    except ImportError:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as _SessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PlaybackStatus,
        )
        from winsdk.windows.storage.streams import DataReader as _DataReader

    WINSDK_AVAILABLE = True
    WINSDK_ERROR = ""
except Exception as _exc:  # pragma: no cover - зависит от окружения
    _SessionManager = None  # type: ignore[assignment]
    _PlaybackStatus = None  # type: ignore[assignment]
    _DataReader = None  # type: ignore[assignment]
    WINSDK_AVAILABLE = False
    WINSDK_ERROR = f"{type(_exc).__name__}: {_exc}"


# Дружелюбные названия источников: подстрока в AppUserModelID -> подпись.
_APP_LABELS: tuple[tuple[str, str], ...] = (
    ("spotify", "Spotify"),
    ("yandex", "Яндекс Музыка"),
    ("msedge", "Edge"),
    ("firefox", "Firefox"),
    ("opera", "Opera"),
    ("brave", "Brave"),
    ("vivaldi", "Vivaldi"),
    ("chrome", "Chrome"),
    ("telegram", "Telegram"),
    ("vlc", "VLC"),
    ("aimp", "AIMP"),
    ("musicbee", "MusicBee"),
    ("foobar", "foobar2000"),
    ("applemusic", "Apple Music"),
    ("itunes", "iTunes"),
    ("deezer", "Deezer"),
    ("soundcloud", "SoundCloud"),
    ("tidal", "TIDAL"),
    ("zunemusic", "Media Player"),
    ("music.ui", "Media Player"),
    ("wmplayer", "Media Player"),
    ("generic", "Плеер"),
)


def friendly_app(app_id: str) -> str:
    """Преобразует 'Spotify.exe' / 'Chrome' в человекочитаемое имя."""
    if not app_id:
        return ""
    low = app_id.lower()
    for needle, label in _APP_LABELS:
        if needle in low:
            return label
    name = app_id.rsplit("\\", 1)[-1]
    if name.lower().endswith(".exe"):
        name = name[:-4]
    return name[:22]


@dataclass
class MediaInfo:
    """Снимок состояния текущей медиа-сессии."""

    has_session: bool = False
    is_playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    app_id: str = ""
    app_name: str = ""
    position_ms: int = 0
    duration_ms: int = 0
    thumbnail: bytes | None = None
    repeat_mode: str = "none"  # none | list | track
    repeat_supported: bool = False  # плеер отдаёт режим повтора через SMTC
    error: str = ""

    @property
    def key(self) -> str:
        """Ключ трека — по нему кэшируется обложка."""
        return f"{self.title}\x1f{self.artist}\x1f{self.album}"


def _seconds(value) -> float:
    try:
        return float(value.total_seconds())
    except Exception:
        return 0.0


def _repeat_name(mode) -> str:
    """MediaPlaybackAutoRepeatMode -> 'none' | 'list' | 'track'."""
    if _RepeatMode is None or mode is None:
        return "none"
    try:
        if mode == _RepeatMode.TRACK:
            return "track"
        if mode == _RepeatMode.LIST:
            return "list"
    except Exception:
        pass
    return "none"


def _buffer_to_bytes(buffer) -> bytes | None:
    """IBuffer -> bytes: pywinrt поддерживает buffer protocol, но есть fallback."""
    if buffer is None:
        return None
    try:
        return bytes(buffer)
    except Exception:
        pass
    try:
        view = memoryview(buffer)
        return bytes(view[: int(getattr(buffer, "length", view.nbytes))])
    except Exception:
        return None


class MediaWorker(QThread):
    """Опрашивает системный микшер и отдаёт снимки через сигнал `updated`."""

    updated = Signal(object)

    def __init__(self, interval: float = 0.8, parent=None) -> None:
        super().__init__(parent)
        self._interval = interval
        self._alive = True
        self._loop: asyncio.AbstractEventLoop | None = None
        self._commands: asyncio.Queue | None = None
        self._manager = None
        self._cover_key = ""
        self._cover_bytes: bytes | None = None
        self._empty_ticks = 0
        self._last = MediaInfo()

    # ------------------------------------------------------------------ api
    def stop(self) -> None:
        self._alive = False

    def send_command(self, name: str, value: int | None = None) -> None:
        """Безопасно из GUI-потока отправляет команду в поток с asyncio."""
        loop, queue = self._loop, self._commands
        if loop is not None and queue is not None and loop.is_running():
            command: object = (name, int(value)) if value is not None else name
            loop.call_soon_threadsafe(queue.put_nowait, command)

    # --------------------------------------------------------------- thread
    def run(self) -> None:  # noqa: D401
        if not WINSDK_AVAILABLE:
            log.error("winsdk недоступен: %s", WINSDK_ERROR)
            self.updated.emit(MediaInfo(error="winsdk недоступен"))
            return

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._commands = asyncio.Queue()
        try:
            loop.run_until_complete(self._main())
        except Exception as exc:  # pragma: no cover
            log.exception("media worker упал")
            self.updated.emit(MediaInfo(error=str(exc)))
        finally:
            self._loop = None
            self._commands = None
            try:
                loop.close()
            except Exception:
                pass

    async def _main(self) -> None:
        while self._alive:
            try:
                info = await asyncio.wait_for(self._collect(), timeout=6.0)
            except asyncio.TimeoutError:
                info = MediaInfo(error="Таймаут запроса к системе")
            except Exception as exc:
                log.debug("collect failed: %s", exc)
                info = MediaInfo(
                    has_session=self._last.has_session,
                    is_playing=self._last.is_playing,
                    title=self._last.title,
                    artist=self._last.artist,
                    album=self._last.album,
                    app_id=self._last.app_id,
                    app_name=self._last.app_name,
                    thumbnail=self._cover_bytes,
                    repeat_mode=self._last.repeat_mode,
                    repeat_supported=self._last.repeat_supported,
                    error=f"{type(exc).__name__}: {exc}",
                )
            handled = False
            try:
                handled = await self._drain_commands()
            except Exception as exc:  # pragma: no cover
                log.debug("command failed: %s", exc)
            self._last = info
            if self._alive:
                self.updated.emit(info)
            if handled:
                # Команда выполнена — сразу перечитываем состояние без паузы.
                continue
            await asyncio.sleep(self._interval)

    # ------------------------------------------------------------ internals
    async def _get_session(self):
        if self._manager is None:
            self._manager = await _SessionManager.request_async()
            log.info("SMTC manager получен")
        session = self._manager.get_current_session()
        if session is None:
            self._empty_ticks += 1
            # Раз в ~6 секунд просим менеджер заново: он мог «протухнуть».
            if self._empty_ticks % 8 == 0:
                try:
                    self._manager = await _SessionManager.request_async()
                except Exception:
                    pass
        else:
            self._empty_ticks = 0
        return session

    async def _collect(self) -> MediaInfo:
        session = await self._get_session()
        if session is None:
            self._cover_key = ""
            self._cover_bytes = None
            return MediaInfo(has_session=False)

        info = MediaInfo(has_session=True)
        try:
            props = await asyncio.wait_for(session.try_get_media_properties_async(), 3.0)
        except Exception as exc:
            log.debug("properties failed: %s", exc)
            props = None

        if props is not None:
            info.title = (props.title or "").strip()
            info.artist = (props.artist or "").strip()
            info.album = (props.album_title or "").strip()
            try:
                info.thumbnail = await self._load_thumbnail(props, info.key)
            except Exception as exc:
                log.debug("thumbnail failed: %s", exc)

        playback = None
        try:
            playback = session.get_playback_info()
        except Exception:
            pass
        status = playback.playback_status if playback is not None else None
        info.is_playing = status == _PlaybackStatus.PLAYING
        raw_repeat = playback.auto_repeat_mode if playback is not None else None
        info.repeat_mode = _repeat_name(raw_repeat)
        info.repeat_supported = raw_repeat is not None

        try:
            info.app_id = session.source_app_user_model_id or ""
        except Exception:
            info.app_id = ""
        info.app_name = friendly_app(info.app_id)

        info.position_ms, info.duration_ms = self._timeline(session, info.is_playing)
        return info

    async def _load_thumbnail(self, props, key: str) -> bytes | None:
        if key == self._cover_key:
            return self._cover_bytes
        self._cover_key = key
        data: bytes | None = None
        try:
            ref = props.thumbnail
            if ref is not None:
                stream = await asyncio.wait_for(ref.open_read_async(), 3.0)
                try:
                    size = int(stream.size)
                    if 0 < size <= 10_000_000:
                        reader = _DataReader(stream)
                        await asyncio.wait_for(reader.load_async(size), 4.0)
                        data = _buffer_to_bytes(reader.read_buffer(size))
                finally:
                    try:
                        stream.close()
                    except Exception:
                        pass
        except Exception as exc:
            log.debug("thumbnail read failed: %s", exc)
            data = None
        self._cover_bytes = data
        return data

    def _timeline(self, session, playing: bool) -> tuple[int, int]:
        try:
            timeline = session.get_timeline_properties()
        except Exception:
            return 0, 0
        if timeline is None:
            return 0, 0
        try:
            start = _seconds(timeline.start_time)
            end = _seconds(timeline.end_time)
            position = _seconds(timeline.position) - start
            duration = max(0.0, end - start)
            if duration <= 0:
                return int(max(0.0, position) * 1000), 0
            if playing:
                try:
                    updated = timeline.last_updated_time
                    if updated is not None:
                        now = dt.datetime.now(dt.timezone.utc)
                        if updated.tzinfo is None:
                            updated = updated.replace(tzinfo=dt.timezone.utc)
                        position += max(0.0, (now - updated).total_seconds())
                except Exception:
                    pass
            position = min(max(position, 0.0), duration)
            return int(position * 1000), int(duration * 1000)
        except Exception:
            return 0, 0

    async def _drain_commands(self) -> bool:
        """Выполняет накопившиеся команды; True — если хоть одна сработала."""
        assert self._commands is not None
        handled = False
        while True:
            try:
                command = self._commands.get_nowait()
            except asyncio.QueueEmpty:
                return handled
            if isinstance(command, tuple):
                name, value = command
            else:
                name, value = command, None
            try:
                session = await self._get_session()
                if session is None:
                    continue
                if name == "toggle":
                    await session.try_toggle_play_pause_async()
                elif name == "next":
                    await session.try_skip_next_async()
                elif name == "prev":
                    await session.try_skip_previous_async()
                elif name == "repeat":
                    await self._cycle_repeat(session)
                elif name == "seek" and value is not None:
                    await self._seek(session, int(value))
                handled = True
            except Exception as exc:
                log.debug("command %s failed: %s", command, exc)

    async def _seek(self, session, position_ms: int) -> None:
        """Перемотка через SMTC. winsdk принимает позицию в тиках (100 нс)."""
        target = max(0.0, position_ms / 1000.0)
        try:
            timeline = session.get_timeline_properties()
        except Exception:
            timeline = None
        if timeline is not None:
            try:
                start = _seconds(timeline.start_time)
                min_seek = _seconds(timeline.min_seek_time)
                max_seek = _seconds(timeline.max_seek_time)
                end = _seconds(timeline.end_time)
                # Некоторые плееры не заполняют min/max seek time.
                low = min_seek if max_seek > min_seek else start
                high = max_seek if max_seek > min_seek else end
                absolute = start + target
                if high > low:
                    absolute = min(max(absolute, low), high)
                target = max(0.0, absolute)
            except Exception:
                pass
        ticks = int(round(target * 10_000_000))
        try:
            result = await session.try_change_playback_position_async(ticks)
            if result is False:
                log.debug("seek отклонён плеером: %s мс", position_ms)
        except Exception as exc:
            log.debug("seek failed: %s", exc)

    async def _cycle_repeat(self, session) -> None:
        """Переключает режим повтора: выкл → все → один трек → выкл."""
        if _RepeatMode is None:
            return
        current = "none"
        try:
            current = _repeat_name(session.get_playback_info().auto_repeat_mode)
        except Exception:
            pass
        target = {"none": "list", "list": "track", "track": "none"}.get(current, "list")
        mode = {
            "none": _RepeatMode.NONE,
            "list": _RepeatMode.LIST,
            "track": _RepeatMode.TRACK,
        }[target]
        await session.try_change_auto_repeat_mode_async(mode)
