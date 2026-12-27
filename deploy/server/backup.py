#!/usr/bin/env python3
"""Copy the Console's SQLite database while it is in use, and keep the newest copies.

    backup.py FOLDER [--database PATH_OR_URL] [--keep 14]

Needs only Python. The database is --database, else OPENSPEC_UI_DATABASE_URL, else the Console's default place. A copy is one file,
`openspec-ui-<UTC time>.sqlite3`, readable by its owner only. Older copies are removed only after the new one is checked and in place.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DATABASE = "~/openspec/data/openspec-ui/openspec-ui.sqlite3"
NAME = re.compile(r"openspec-ui-(\d{8}T\d{6}Z)\.sqlite3")
STAMP = "%Y%m%dT%H%M%SZ"


class BackupError(RuntimeError):
    """The message is what the user needs to know."""


def database_path(value: str) -> Path:
    """The file named by a path or a `sqlite:///` URL."""
    if "://" in value:
        if not value.startswith("sqlite:///"):
            raise BackupError(f"not a SQLite database: {value.split('://')[0]}://...")
        value = value.removeprefix("sqlite:///")
    return Path(value).expanduser()


def copies(folder: Path) -> list[Path]:
    """The backups in a folder, oldest first; other files are never looked at."""
    return sorted(p for p in folder.iterdir() if NAME.fullmatch(p.name) and p.is_file())


def made_at(copy: Path) -> datetime:
    return datetime.strptime(NAME.fullmatch(copy.name)[1], STAMP).replace(tzinfo=timezone.utc)


def check(copy: Path) -> None:
    """Raise unless the file is a whole database with tables in it. Leaves no files beside it."""
    try:
        with closing(sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as db:
            found = db.execute("PRAGMA integrity_check").fetchone()[0]
            tables = db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
    except sqlite3.Error as e:
        raise BackupError(f"{copy} is damaged: {e}") from None
    if found != "ok" or not tables:
        raise BackupError(f"{copy} is damaged: {found if found != 'ok' else 'it has no tables'}")


def prune(folder: Path, keep: int) -> list[Path]:
    old = copies(folder)[:-keep]
    for copy in old:
        copy.unlink()
    return old


def back_up(database: Path, folder: Path, keep: int, now: datetime | None = None) -> Path:
    if not database.is_file():
        raise BackupError(f"there is no database at {database}")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / f"openspec-ui-{(now or datetime.now(timezone.utc)).strftime(STAMP)}.sqlite3"
    if target.exists():
        raise BackupError(f"{target} already exists")
    partial = folder / f".{target.name}.partial"
    try:
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=rw", uri=True, timeout=30)) as source, \
                closing(sqlite3.connect(partial)) as copy:
            source.backup(copy)  # one step: a consistent state, whatever is written meanwhile
            copy.execute("PRAGMA journal_mode=DELETE")  # so the copy is one file; the Console switches it back when it opens it
        check(partial)
        os.replace(partial, target)
    except (sqlite3.Error, OSError) as e:
        raise BackupError(f"cannot copy {database} to {target}: {e}") from None
    finally:
        for leftover in (partial, *(Path(f"{partial}{end}") for end in ("-journal", "-wal", "-shm"))):
            leftover.unlink(missing_ok=True)
    prune(folder, keep)
    return target


def count(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return int(value)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Copy the Console's SQLite database while it is in use.")
    p.add_argument("folder", type=Path, help="where the copies are kept")
    p.add_argument("--database", default=os.environ.get("OPENSPEC_UI_DATABASE_URL") or DEFAULT_DATABASE)
    p.add_argument("--keep", type=count, default=14, help="how many copies to keep (default 14)")
    args = p.parse_args(argv)
    try:
        made = back_up(database_path(args.database), args.folder.expanduser(), args.keep)
    except (BackupError, OSError) as e:
        print(f"backup: {e}", file=sys.stderr)
        return 1
    print(f"backup: wrote {made} ({made.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
