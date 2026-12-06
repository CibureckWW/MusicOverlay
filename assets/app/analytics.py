"""Аналитика прослушиваний: SQLite-история и статистика в отдельном потоке.

Все обращения к базе (запись, агрегаты для статистики) выполняются в
`AnalyticsWorker` — QThread со своей очередью событий. GUI-поток только
отправляет снимки состояния плеера и получает готовые цифры сигналом,
поэтому анимации и отрисовка карточки не ждут диск.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import queue
import sqlite3
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import QThread, Signal

from .config import ANALYTICS_PATH
from .media import MediaInfo

log = logging.getLogger(__name__)

# Трек попадает в историю, только если играл непрерывно дольше 30 секунд.
MIN_PLAY_MS = 30_000
# Как часто обновлять длительность уже засчитанного трека.
SAVE_EVERY_MS = 5_000
# Ограничение шага на случай сна/зависания системы: не считаем «прыжки».
MAX_TICK_S = 3.0


# --------------------------------------------------------------------- данные
@dataclass(frozen=True)
class PlaybackState:
    """Лёгкий снимок состояния плеера — без обложки и прочих тяжёлых полей."""

    has_session: bool = False
    is_playing: bool = False
    key: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    app_name: str = ""


@dataclass(frozen=True)
class TopTrack:
    """Строка топа: исполнитель, трек и число засчитанных прослушиваний."""

    artist: str
    title: str
    plays: int


@dataclass(frozen=True)
class AnalyticsStats:
    """Готовый снимок статистики для окна настроек."""

    today_plays: int = 0
    today_ms: int = 0
    today_artist: str = ""
    today_artist_plays: int = 0
    week_top: tuple[TopTrack, ...] = ()
    total_ms: int = 0
    generated: float = 0.0


# --------------------------------------------------------------------- формат
def plural_ru(number: int, one: str, few: str, many: str) -> str:
    """Русское склонение: 1 час, 2 часа, 5 часов."""
    number = abs(int(number))
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


def _minutes(ms: int) -> int:
    ms = max(0, int(ms))
    if ms <= 0:
        return 0
    # Даже короткое, но засчитанное прослушивание не показываем как «0 минут».
    return max(1, int(round(ms / 60_000.0)))


def format_today(ms: int) -> str:
    """«2 часа 14 минут» / «14 минут» — для длительности за сегодня."""
    minutes = _minutes(ms)
    hours, rest = divmod(minutes, 60)
    if hours:
        tail = (
            f" {rest} {plural_ru(rest, 'минута', 'минуты', 'минут')}" if rest else ""
        )
        return f"{hours} {plural_ru(hours, 'час', 'часа', 'часов')}{tail}"
    return f"{rest} {plural_ru(rest, 'минута', 'минуты', 'минут')}"


def format_total(ms: int) -> str:
    """Умный формат за всё время: после суток — «1 дн. 2 ч. 3 мин.»."""
    minutes = _minutes(ms)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} дн. {hours} ч. {mins} мин."
    if hours:
        return f"{hours} ч. {mins} мин."
    return f"{mins} мин."


# ------------------------------------------------------------------------ БД
SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    track_key   TEXT    NOT NULL,
    title       TEXT    NOT NULL,
    artist      TEXT    NOT NULL,
    album       TEXT    NOT NULL DEFAULT '',
    app_name    TEXT    NOT NULL DEFAULT '',
    started_at  TEXT    NOT NULL,
    day         TEXT    NOT NULL,
    played_ms   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_plays_day ON plays(day);
CREATE INDEX IF NOT EXISTS idx_plays_key ON plays(track_key);
"""


def connect_db(path: str) -> sqlite3.Connection:
    """Открывает (при необходимости создаёт) базу аналитики."""
    folder = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        pass
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.DatabaseError:
        pass
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def query_stats(
    conn: sqlite3.Connection, today: dt.date | None = None
) -> AnalyticsStats:
    """Считает все цифры для вкладки «Статистика» (запросы лёгкие, но в потоке)."""
    today = today or dt.date.today()
    day = today.isoformat()
    week_start = (today - dt.timedelta(days=6)).isoformat()

    today_plays = int(
        conn.execute("SELECT COUNT(*) FROM plays WHERE day = ?", (day,)).fetchone()[0]
    )
    today_ms = int(
        conn.execute(
            "SELECT COALESCE(SUM(played_ms), 0) FROM plays WHERE day = ?", (day,)
        ).fetchone()[0]
    )
    total_ms = int(
        conn.execute("SELECT COALESCE(SUM(played_ms), 0) FROM plays").fetchone()[0]
    )

    artist_row = conn.execute(
        """
        SELECT artist, COUNT(*) AS plays
        FROM plays
        WHERE day = ?
        GROUP BY artist
        ORDER BY plays DESC, SUM(played_ms) DESC, MAX(id) DESC
        LIMIT 1
        """,
        (day,),
    ).fetchone()

    week_rows = conn.execute(
        """
        SELECT artist, title, COUNT(*) AS plays
        FROM plays
        WHERE day >= ?
        GROUP BY track_key
        ORDER BY plays DESC, MAX(id) DESC
        LIMIT 10
        """,
        (week_start,),
    ).fetchall()

    return AnalyticsStats(
        today_plays=today_plays,
        today_ms=today_ms,
        today_artist=(artist_row["artist"] if artist_row else ""),
        today_artist_plays=(int(artist_row["plays"]) if artist_row else 0),
        week_top=tuple(
            TopTrack(
                artist=str(row["artist"]),
                title=str(row["title"]),
                plays=int(row["plays"]),
            )
            for row in week_rows
        ),
        total_ms=total_ms,
        generated=time.time(),
    )


# -------------------------------------------------------------------- worker
class AnalyticsWorker(QThread):
    """Пишет историю и считает статистику в фоновом потоке."""

    stats_ready = Signal(object)

    def __init__(
        self,
        db_path: str | None = None,
        min_play_ms: int = MIN_PLAY_MS,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._db_path = db_path or ANALYTICS_PATH
        self._min_play_ms = max(0, int(min_play_ms))
        self._events: queue.Queue[tuple[str, object | None]] = queue.Queue()
        self._alive = True

        self._key = ""
        self._title = ""
        self._artist = ""
        self._album = ""
        self._app_name = ""
        self._started_at = ""
        self._day = ""
        self._played_ms = 0.0
        self._saved_ms = 0.0
        self._row_id: int | None = None
        self._last_tick: float | None = None

    # ------------------------------------------------------------------ api
    def update_state(self, info: MediaInfo) -> None:
        """Вызывается из GUI-потока при каждом обновлении плеера."""
        if not self._alive:
            return
        state = PlaybackState(
            has_session=bool(info.has_session and info.title),
            is_playing=bool(info.is_playing),
            key=info.key if info.has_session else "",
            title=info.title,
            artist=info.artist,
            album=info.album,
            app_name=info.app_name,
        )
        self._events.put(("state", state))

    def request_stats(self) -> None:
        """Просит поток пересчитать статистику (вкладка открыта/обновление)."""
        if self._alive:
            self._events.put(("stats", None))

    def stop(self) -> None:
        self._alive = False
        self._events.put(("stop", None))

    # --------------------------------------------------------------- thread
    def run(self) -> None:  # noqa: D401
        conn: sqlite3.Connection | None = None
        try:
            conn = connect_db(self._db_path)
        except Exception:  # pragma: no cover - зависит от ФС
            log.exception("не удалось открыть базу аналитики")
            self._alive = False
            self.stats_ready.emit(AnalyticsStats())
            return

        try:
            while self._alive:
                try:
                    kind, payload = self._events.get(timeout=0.5)
                except queue.Empty:
                    continue
                if kind == "stop":
                    break
                if kind == "stats":
                    self._emit_stats(conn)
                elif kind == "state" and isinstance(payload, PlaybackState):
                    self._on_state(conn, payload)
            self._finalize(conn)
            self._emit_stats(conn)
        except Exception:  # pragma: no cover
            log.exception("поток аналитики упал")
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------ internals
    def _on_state(self, conn: sqlite3.Connection, state: PlaybackState) -> None:
        now = time.monotonic()
        if self._key and self._last_tick is not None:
            self._played_ms += self._elapsed(now) * 1000.0
        self._last_tick = now

        playing_key = state.key if (state.has_session and state.is_playing) else ""

        if not playing_key:
            self._finalize(conn)
            return

        if playing_key != self._key:
            self._finalize(conn)
            self._begin(state)
            return

        if self._row_id is None:
            if self._played_ms >= self._min_play_ms:
                self._insert(conn)
                self._emit_stats(conn)
        elif self._played_ms - self._saved_ms >= SAVE_EVERY_MS:
            self._save(conn)
            self._emit_stats(conn)

    def _elapsed(self, now: float) -> float:
        assert self._last_tick is not None
        return min(max(now - self._last_tick, 0.0), MAX_TICK_S)

    def _begin(self, state: PlaybackState) -> None:
        self._key = state.key
        self._title = state.title or "Без названия"
        self._artist = state.artist or "Неизвестный исполнитель"
        self._album = state.album
        self._app_name = state.app_name
        local_now = dt.datetime.now().astimezone()
        self._started_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        self._day = local_now.date().isoformat()
        self._played_ms = 0.0
        self._saved_ms = 0.0
        self._row_id = None

    def _insert(self, conn: sqlite3.Connection) -> None:
        cursor = conn.execute(
            """
            INSERT INTO plays
                (track_key, title, artist, album, app_name, started_at, day, played_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self._key,
                self._title,
                self._artist,
                self._album,
                self._app_name,
                self._started_at,
                self._day,
                int(self._played_ms),
            ),
        )
        self._row_id = int(cursor.lastrowid)
        self._saved_ms = self._played_ms
        conn.commit()

    def _save(self, conn: sqlite3.Connection) -> None:
        if self._row_id is None:
            return
        conn.execute(
            "UPDATE plays SET played_ms = ? WHERE id = ?",
            (int(self._played_ms), self._row_id),
        )
        self._saved_ms = self._played_ms
        conn.commit()

    def _finalize(self, conn: sqlite3.Connection) -> None:
        if not self._key:
            self._reset()
            return
        if self._row_id is not None:
            self._save(conn)
            self._emit_stats(conn)
        elif self._played_ms >= self._min_play_ms:
            self._insert(conn)
            self._emit_stats(conn)
        self._reset()

    def _reset(self) -> None:
        self._key = ""
        self._title = ""
        self._artist = ""
        self._album = ""
        self._app_name = ""
        self._started_at = ""
        self._day = ""
        self._played_ms = 0.0
        self._saved_ms = 0.0
        self._row_id = None

    def _emit_stats(self, conn: sqlite3.Connection) -> None:
        try:
            stats = replace(query_stats(conn), generated=time.time())
        except Exception:  # pragma: no cover
            log.exception("не удалось посчитать статистику")
            return
        self.stats_ready.emit(stats)
