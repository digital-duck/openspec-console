"""Engine creation. The database URL comes from Settings and nowhere else."""

from __future__ import annotations

import time
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url

from ..config import Settings


def ensure_folder(url: str) -> None:
    """A database kept in a file needs its folder; other databases are left alone."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database and parsed.database != ":memory:":
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)


# How long a connection waits for a lock held by another connection or process.
BUSY_TIMEOUT_MS = 30_000


def _is_memory(database: str | None) -> bool:
    return not database or database == ":memory:" or database.startswith("file::memory:")


def _enter_wal(cursor) -> None:  # noqa: ANN001
    """Switch a file to WAL if it is not in it. Changing the mode needs the file to itself and SQLite does not apply the
    lock wait to it: another process holding a lock, or switching at the same moment, makes it fail at once. So look first
    (nothing to do once any process has switched it), and otherwise try again until the lock wait is used up. If it never
    works the Console carries on in the old mode."""
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            if cursor.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
                return
            cursor.execute("PRAGMA journal_mode=WAL")
            return
        except Exception as e:  # noqa: BLE001  the driver's own error class is not imported here
            if "locked" not in str(e).lower() and "busy" not in str(e).lower():
                raise
            if time.monotonic() >= deadline:
                return
            time.sleep(0.05)


def configure_sqlite(engine: Engine, database: str | None) -> None:
    """Make several users of one SQLite file safe: wait for locks, and let readers pass a writer.

    This is the only place that sends SQLite-specific statements; the repository stays portable.
    Another database, or a SQLite one in memory, gets none of it. The journal mode is asked for,
    not required: on a filesystem that cannot use it SQLite keeps its mode and the Console works.
    """
    if engine.dialect.name != "sqlite":
        return
    in_file = not _is_memory(database)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")  # first, so the next one waits too
            if in_file:
                _enter_wal(cursor)
        finally:
            cursor.close()


def make_engine(settings: Settings) -> Engine:
    ensure_folder(settings.database_url)
    engine = create_engine(settings.database_url)
    configure_sqlite(engine, make_url(settings.database_url).database)
    return engine
