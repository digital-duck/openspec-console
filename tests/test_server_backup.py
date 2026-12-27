"""The server's files in deploy/server: the backup, its download, and the services."""
import configparser
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "deploy" / "server"
sys.path.insert(0, str(SERVER))

import backup  # noqa: E402
import pull_backups  # noqa: E402

NOW = datetime(2026, 12, 26, 3, 30, tzinfo=timezone.utc)


def rows(path):
    with closing(sqlite3.connect(path)) as db:
        return [r[0] for r in db.execute("select x from t order by x")]


def names(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "data" / "c.sqlite3"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as db:
        db.execute("pragma journal_mode=wal")
        db.execute("create table t (x)")
        db.execute("insert into t values (1)")
        db.commit()
    return path


# --- making a backup

def test_a_backup_during_an_open_write_holds_what_was_committed(database, tmp_path):
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("insert into t values (2)")
        writer.commit()  # still only in the -wal file
        writer.execute("insert into t values (3)")
        made = backup.back_up(database, tmp_path / "b", 14, NOW)
        writer.commit()  # the write is not disturbed
    assert names(tmp_path / "b") == ["openspec-ui-20261226T033000Z.sqlite3"]
    assert made.stat().st_mode & 0o777 == 0o600 and made.parent.stat().st_mode & 0o777 == 0o700
    backup.check(made)
    assert rows(made) == [1, 2] and rows(database) == [1, 2, 3]


def test_old_copies_go_and_other_files_stay(database, tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine")
    (folder / "openspec-ui-old.sqlite3").write_text("mine too")
    for day in range(4):
        backup.back_up(database, folder, 2, NOW + timedelta(days=day))
    assert names(folder) == ["notes.txt", "openspec-ui-20261228T033000Z.sqlite3", "openspec-ui-20261229T033000Z.sqlite3",
                             "openspec-ui-old.sqlite3"]


def test_a_missing_database_is_an_error_and_is_not_created(tmp_path, capsys):
    assert backup.main([str(tmp_path / "b"), "--database", str(tmp_path / "none.sqlite3")]) == 1
    assert "there is no database at" in capsys.readouterr().err
    assert not (tmp_path / "none.sqlite3").exists()


def test_a_failed_copy_leaves_nothing_and_removes_nothing(database, tmp_path):
    folder = tmp_path / "b"
    for day in range(2):
        backup.back_up(database, folder, 5, NOW + timedelta(days=day))
    before = names(folder)
    database.write_bytes(b"not a database, but long enough to be read as one" * 50)
    for end in ("-wal", "-shm"):
        Path(f"{database}{end}").unlink(missing_ok=True)
    with pytest.raises(backup.BackupError):
        backup.back_up(database, folder, 1, NOW + timedelta(days=2))
    assert names(folder) == before
    database.write_bytes(b"")  # opens without an error, but there is nothing in it
    with pytest.raises(backup.BackupError, match="no tables"):
        backup.back_up(database, folder, 1, NOW + timedelta(days=2))
    assert names(folder) == before


def test_which_database(monkeypatch, tmp_path):
    assert backup.database_path("sqlite:////a/b.db") == Path("/a/b.db")
    assert backup.database_path("sqlite:///~/b.db") == Path.home() / "b.db" and backup.database_path("~/b.db") == Path.home() / "b.db"
    with pytest.raises(backup.BackupError, match="not a SQLite database: postgresql://...$"):  # and no password in the message
        backup.database_path("postgresql://me:secret@host/db")
    from openspec_ui.config import Settings, expand_database_url
    assert backup.database_path(backup.DEFAULT_DATABASE) == backup.database_path(expand_database_url(Settings().database_url))


# --- downloading

@pytest.fixture
def server(tmp_path, monkeypatch):
    """A folder in place of the server: the real rsync, with `HOST:` cut off by a wrapper."""
    real = shutil.which("rsync")
    if not real:
        pytest.skip("rsync is not installed")
    folder, tools = tmp_path / "server", tmp_path / "bin"
    folder.mkdir()
    tools.mkdir()
    wrapper = tools / "rsync"
    wrapper.write_text(f"""#!{sys.executable}
import os, sys
if os.path.exists({str(tmp_path / 'down')!r}):
    sys.exit("ssh: connect to host: Connection timed out")
args = [a.removeprefix("host:") for a in sys.argv[1:]]
os.execv({real!r}, [{real!r}, *args])
""")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    return folder


def download(server, tmp_path, now=NOW, keep=30):
    return pull_backups.pull(f"host:{server}", tmp_path / "here", keep, timedelta(days=2), now)


def test_new_backups_come_and_stay_when_the_server_has_none(server, database, tmp_path):
    for day in range(3):
        backup.back_up(database, server, 14, NOW + timedelta(days=day))
    (server / "private.txt").write_text("not a backup")
    late = NOW + timedelta(days=2, hours=1)
    assert download(server, tmp_path, late) == (3, tmp_path / "here" / "openspec-ui-20261228T033000Z.sqlite3")
    got = names(tmp_path / "here")
    assert len(got) == 3 and "private.txt" not in got
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in (tmp_path / "here").iterdir())
    for p in server.iterdir():
        p.unlink()
    assert download(server, tmp_path, late)[0] == 0 and names(tmp_path / "here") == got


def test_only_the_newest_are_kept_here(server, database, tmp_path):
    for day in range(3):
        backup.back_up(database, server, 14, NOW + timedelta(days=day))
    download(server, tmp_path, NOW + timedelta(days=2), keep=2)
    assert names(tmp_path / "here") == ["openspec-ui-20261227T033000Z.sqlite3", "openspec-ui-20261228T033000Z.sqlite3"]


@pytest.mark.parametrize("trouble, message", [("down", "Connection timed out"), ("damaged", "is damaged.*Delete that file"),
                                              ("old", "is 5 days old")])
def test_trouble_is_an_error_and_removes_nothing(server, database, tmp_path, trouble, message):
    for day in range(2):
        backup.back_up(database, server, 14, NOW + timedelta(days=day))
    now = NOW + timedelta(days=1)
    download(server, tmp_path, now)
    before = names(tmp_path / "here")
    if trouble == "down":
        (tmp_path / "down").touch()
    elif trouble == "damaged":
        (server / "openspec-ui-20261228T033000Z.sqlite3").write_bytes(b"half a file" * 100)
        before.append("openspec-ui-20261228T033000Z.sqlite3")
    else:
        now += timedelta(days=5)
    with pytest.raises(backup.BackupError, match=message):
        download(server, tmp_path, now, keep=1)
    assert names(tmp_path / "here") == before


@pytest.mark.parametrize("source", ["folder", "--delete:x", "host:"])
def test_a_source_that_is_not_a_folder_on_a_host_is_refused(tmp_path, source):
    with pytest.raises(backup.BackupError, match="is not HOST:FOLDER"):
        pull_backups.pull(source, tmp_path / "here", 30, timedelta(days=2))


# --- the services

def unit(name):
    parsed = configparser.ConfigParser(interpolation=None, strict=False)
    parsed.optionxform = str
    parsed.read(SERVER / name)
    return parsed


@pytest.mark.parametrize("name, command", [("engine", "serve"), ("ui", "ui")])
def test_the_console_services(name, command):
    from openspec_ui.cli import _parser

    found = unit(f"openspec-console-{name}.service")
    service = found["Service"]
    assert service["User"] == "console" and service["NoNewPrivileges"] == "yes" and service["Restart"] == "on-failure"
    assert int(found["Unit"]["StartLimitBurst"]) * int(service["RestartSec"]) < int(found["Unit"]["StartLimitIntervalSec"])
    program, *args = service["ExecStart"].split()
    assert program.endswith("/bin/openspec-console") and _parser().parse_args(args).cmd == command
    assert found["Install"]["WantedBy"] == "multi-user.target"


def test_the_backup_units_name_the_scripts_and_catch_up():
    service = unit("openspec-console-backup.service")["Service"]
    assert service["User"] == "console" and service["NoNewPrivileges"] == "yes"
    assert Path(service["ExecStart"].split()[1]).name == "backup.py"
    assert Path(unit("openspec-backups-pull.service")["Service"]["ExecStart"].split()[1]).name == "pull_backups.py"
    for timer in ("openspec-console-backup.timer", "openspec-backups-pull.timer"):
        assert unit(timer)["Timer"]["Persistent"] == "true" and unit(timer)["Install"]["WantedBy"] == "timers.target"


def test_the_environment_file_has_no_bind_address_or_relative_path():
    lines = [l for l in (SERVER / "openspec-console.env").read_text().splitlines() if l and not l.startswith("#")]
    env = dict(l.split("=", 1) for l in lines)
    assert "OPENSPEC_UI_BIND_HOST" not in env and "$" not in env["PATH"]
    assert all(p.startswith("/") for v in env.values() for p in v.split(":"))


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd is not installed")
def test_systemd_accepts_the_units(tmp_path):
    for f in SERVER.glob("*.*"):
        if f.suffix in (".service", ".timer"):  # the programs and the user are only on the server
            text = "\n".join("ExecStart=/bin/true" if l.startswith("ExecStart=") else l for l in f.read_text().splitlines()
                             if not l.startswith("User="))
            (tmp_path / f.name).write_text(text + "\n")
    done = subprocess.run(["systemd-analyze", "verify", "--man=no", *map(str, sorted(tmp_path.iterdir()))], capture_output=True, text=True)
    assert done.returncode == 0 and str(tmp_path) not in done.stderr, done.stderr
