#!/usr/bin/env python3
"""Download the server's backups to this computer. Runs on your computer, not on the server.

    pull_backups.py HOST:FOLDER LOCAL_FOLDER [--keep 30] [--max-age-days 2]

Copies the backups that are not here yet with rsync over SSH, then checks the newest one and its age. A copy that is gone on the
server stays here. Only when everything is in order are copies beyond --keep removed; keep at least as many as the server does (14).
Needs `rsync`, and `backup.py` beside this file.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backup import BackupError, check, copies, count, made_at, prune

SSH = "ssh -o BatchMode=yes -o ConnectTimeout=20"  # a timer cannot answer a question


def pull(source: str, folder: Path, keep: int, max_age: timedelta, now: datetime | None = None) -> tuple[int, Path]:
    """Returns how many copies came, and the newest."""
    if ":" not in source or source.startswith("-") or source.endswith(":"):
        raise BackupError(f"{source!r} is not HOST:FOLDER")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    before = set(copies(folder))
    try:
        done = subprocess.run(["rsync", "-rt", "--chmod=F600", "--ignore-existing", "--timeout=120", "-e", SSH,
                               "--include=/openspec-ui-*.sqlite3", "--exclude=*", source.rstrip("/") + "/", f"{folder}/"],
                              capture_output=True, text=True)
    except FileNotFoundError:
        raise BackupError("rsync is not installed on this computer") from None
    if done.returncode:
        raise BackupError(f"cannot download from {source}: {done.stderr.strip() or f'rsync ended with {done.returncode}'}")
    have = copies(folder)
    if not have:
        raise BackupError(f"there are no backups in {source} and none here")
    newest = have[-1]
    try:
        check(newest)
    except BackupError as e:
        raise BackupError(f"{e}. Delete that file to download it again.") from None
    age = (now or datetime.now(timezone.utc)) - made_at(newest)
    if age > max_age:
        raise BackupError(f"the newest backup, {newest.name}, is {age.days} days old: check the backup timer on the server")
    prune(folder, keep)
    return len(set(have) - before), newest


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Download the server's backups to this computer.")
    p.add_argument("source", help="HOST:FOLDER, as for rsync")
    p.add_argument("folder", type=Path, help="where the copies are kept on this computer")
    p.add_argument("--keep", type=count, default=30, help="how many copies to keep here (default 30)")
    p.add_argument("--max-age-days", type=count, default=2, help="fail when the newest is older (default 2)")
    args = p.parse_args(argv)
    try:
        new, newest = pull(args.source, args.folder.expanduser(), args.keep, timedelta(days=args.max_age_days))
    except (BackupError, OSError) as e:
        print(f"pull_backups: {e}", file=sys.stderr)
        return 1
    print(f"pull_backups: {new} new, the newest is {newest.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
