"""Setting up from the Settings page: the stores (checkouts) that hold the specs, their backup, and registering and moving code repos.

The store command does the work and owns the rules about checkouts and registering; this runs it. A step that changes something is
a job: one at a time, in a thread, kept in memory only. Values reach commands as single arguments after `--` or as `--name=value`,
never through a shell.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import signal
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from .app_settings import SettingsError
from .chat import ChatService
from .roadmap import RoadmapError, RoadmapTool
from .worktrees import _env as quiet_env

log = logging.getLogger(__name__)

HOME = Path("~/openspec")
DEFAULT_STORE = "my-store"
TOOLING_ID = "openspec-store"  # registering it makes its checkout the command's default, so it is not offered as an example
EXAMPLES_URL = "https://github.com/digital-duck/openspec-store.git"
SOURCE_URL = "https://github.com/digital-duck/openspec-console.git"
JOB_SECONDS = 15 * 60.0
QUICK_SECONDS = 50.0
OUTPUT_KEPT = 8000
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
_SCP = re.compile(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:[^\s]+")


class SetupError(RuntimeError):
    """A setup step cannot be done; the message is safe to show."""


class SetupBusy(SetupError):
    """Another step or an agent turn is in the way."""


def check_source(value: str, what: str = "folder or git URL") -> tuple[str, bool]:
    """(the value to pass on, whether it is a URL). A refused URL is not repeated: it may hold a secret."""
    value = value.strip()
    if not value:
        raise SetupError(f"Enter a {what}.")
    if "://" in value:
        try:
            parts = urlsplit(value)
            host, secret = parts.hostname, parts.password is not None or (parts.scheme.lower() == "https" and "@" in parts.netloc)
        except ValueError:
            raise SetupError("That is not a valid URL.") from None
        if secret:
            raise SetupError("The URL carries a user name, password or token. Leave it out; git signs in with its own setup.")
        if parts.scheme.lower() not in ("https", "ssh") or not host or host.startswith("-"):
            raise SetupError("Use an https:// or SSH address of a git repo.")
        return value, True
    if _SCP.fullmatch(value) and not value.startswith("-"):
        return value, True
    if not value.startswith(("/", "~")):
        raise SetupError("Enter a full folder path, starting with / or ~, or a git URL.")
    folder = Path(value).expanduser()
    if not folder.is_dir():
        raise SetupError(f"{folder} is not a folder on the engine's machine.")
    return str(folder.resolve()), False


class SetupService:
    def __init__(self, roadmaps: RoadmapTool, chat: ChatService, home: Path = HOME, job_seconds: float = JOB_SECONDS) -> None:
        self.roadmaps, self.chat, self.home, self.job_seconds = roadmaps, chat, home.expanduser(), job_seconds
        self._lock = threading.Lock()
        self._job: Optional[dict[str, Any]] = None
        self._process: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._previewed: Optional[tuple[str, str, Optional[str]]] = None
        self._previewed_move: Optional[tuple[str, str, str, bool]] = None
        self._closed = False

    # --- running commands

    def _run(self, argv: list[str], seconds: float, job: bool = False) -> tuple[int, str, str]:
        """(exit code, output, errors). Git never asks: no prompt, no standard input. Its own process group, so all of it ends."""
        try:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       errors="replace", env=quiet_env(), start_new_session=True)
        except FileNotFoundError:
            raise SetupError(f"`{Path(argv[0]).name}` was not found on the engine's machine.") from None
        except OSError as e:
            raise SetupError(f"cannot run `{Path(argv[0]).name}`: {e}") from None
        if job:
            self._process = process
            if self._closed:  # shut down between the start of the job and now
                self._end(process)
        try:
            out, err = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            self._end(process)
            process.communicate()
            raise SetupError(f"It did not finish within {seconds:g} seconds and was ended.") from None
        finally:
            if job:
                self._process = None
        return process.returncode, out, err

    @staticmethod
    def _end(process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, AttributeError):  # already gone, or no process groups on this system
            process.kill()

    def _why(self, code: int, out: str, err: str) -> str:
        text = (err.strip() or out.strip() or f"exit code {code}").removeprefix("Error: ")
        if "No such command" in text or "No such option" in text:
            return f"`{self.roadmaps.name}` is too old for this. Update it: pip install -U openspec-store"
        return text[-OUTPUT_KEPT:]

    def _store(self, *args: str, seconds: float = QUICK_SECONDS, job: bool = False) -> str:
        code, out, err = self._run([self.roadmaps.binary, *args], self.job_seconds if job else seconds, job)
        if code:
            raise SetupError(self._why(code, out, err))
        return out

    def _json(self, *args: str, job: bool = False) -> dict[str, Any]:
        out = self._store(*args, job=job)
        try:
            found = json.loads(out)
        except ValueError:
            found = None
        if not isinstance(found, dict):
            raise SetupError(f"unexpected output of `{self.roadmaps.name} {args[0]}`")
        return found

    # --- jobs

    def _start(self, kind: str, title: str, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise SetupBusy("The engine is shutting down.")
            if self._job and self._job["state"] == "running":
                raise SetupBusy(f"Wait until this is done: {self._job['title']}")
            job = {"id": str(uuid.uuid4()), "kind": kind, "title": title, "state": "running", "message": None, "warning": None,
                   "confirm": False, "output": "", "result": None, "started_at": datetime.now(timezone.utc).isoformat()}
            self._job = job

        def run() -> None:
            try:
                ended = {"state": "done", **work()}
            except (SetupError, SettingsError, RoadmapError) as e:
                ended = {"state": "failed", "message": str(e), "confirm": getattr(e, "confirm", False)}
            except Exception:
                log.exception("a setup step failed")
                ended = {"state": "failed", "message": "It failed for a reason the engine did not expect; its log has the details."}
            self.roadmaps.forget()
            self._job = {**job, **ended}  # replaced as a whole: a reader never sees half of it

        self._thread = threading.Thread(target=run, name="setup", daemon=True)
        self._thread.start()
        return dict(job)

    def shutdown(self) -> None:
        self._closed = True
        process = self._process
        if process:
            self._end(process)

    # --- the stores

    def checkouts(self) -> list[dict[str, Any]]:
        """The checkouts in force: [{path, name, source: environment | command | page, example}]."""
        found: dict[Path, dict[str, Any]] = {}

        def add(path: Path, source: str, example: bool = False) -> None:
            found.setdefault(path.resolve(), {"path": str(path), "name": path.name, "source": source, "example": example})

        for folder in self.roadmaps.store_dirs:
            add(folder, "environment")
        if not self.roadmaps.store_dirs:
            try:
                own = next((s for s in self.roadmaps.stores() if s["id"] == TOOLING_ID), None)
            except RoadmapError:  # a new user has none
                own = None
            page = {Path(c["path"]).resolve() for c in self.chat.app_settings.checkouts()}
            if own and Path(own["checkout"]).resolve() not in page:
                add(Path(own["checkout"]), "command")
        for c in self.chat.app_settings.checkouts():
            add(Path(c["path"]), "page", c["example"])
        return list(found.values())

    def _mine(self, path: str) -> str:
        """The checkout of that path, if it is one the user may write to."""
        for c in self.checkouts():
            if c["path"] == path:
                if c["example"]:
                    raise SetupError(f"{c['name']} holds examples of somebody else; pick a store of your own.")
                return path
        raise SetupError("Pick one of the stores in use.")

    def state(self) -> dict[str, Any]:
        return {"stores": self.checkouts(), "job": self._job, "default_name": DEFAULT_STORE, "home": str(self.home),
                "examples_url": EXAMPLES_URL, "source_url": SOURCE_URL, "source_folder": str(self.home / "openspec-console")}

    def backups(self) -> list[dict[str, Any]]:
        """For each of the user's checkouts what `backup` says, or `error`."""
        def one(c: dict[str, Any]) -> dict[str, Any]:
            try:
                return {**self._json("backup", f"--store={c['path']}", "--json"), "path": c["path"], "name": c["name"], "error": None}
            except SetupError as e:
                return {"path": c["path"], "name": c["name"], "error": str(e)}

        mine = [c for c in self.checkouts() if not c["example"]]
        with ThreadPoolExecutor(4) as pool:
            return list(pool.map(one, mine))

    def create(self, name: str) -> dict[str, Any]:
        name = name.strip() or DEFAULT_STORE
        if not _NAME.fullmatch(name):
            raise SetupError("A store's name has letters, digits, '.', '-' and '_' only, and starts with a letter or digit.")
        self.chat.app_settings.checkouts()  # an unusable settings file stops here, before anything is made
        folder = self.home / name

        def work() -> dict[str, Any]:
            made = self._json("setup", "--json", "--", str(folder), job=True)
            self.chat.app_settings.add_checkout(folder)
            return {"message": f"Created {folder}. Register your repos into it below.", "result": made,
                    "warning": f"The first commit was refused: {made['problem']}" if made.get("problem") else None}

        return self._start("create", f"Creating the store {name}", work)

    def connect(self, source: str) -> dict[str, Any]:
        source, _ = check_source(source)
        self.chat.app_settings.checkouts()

        def work() -> dict[str, Any]:
            found = self._json("connect", "--json", "--", source, job=True)
            self.chat.app_settings.add_checkout(Path(found["folder"]))
            skipped = [f"{s['id']}: {s['reason']}" for s in found["stores"] if s["state"] == "skipped"]
            count = sum(s["state"] == "registered" for s in found["stores"])
            return {"message": f"Connected {found['folder']}, with {count} repo store(s).", "result": found,
                    "warning": "Left as they were: " + "; ".join(skipped) if skipped else None}

        return self._start("connect", "Connecting a store", work)

    def push(self, path: str, remote: Optional[str], allow_public: bool) -> dict[str, Any]:
        path = self._mine(path)
        args = ["backup", f"--store={path}", "--push", "--json"]
        if remote and remote.strip():
            remote, is_url = check_source(remote, "git URL")
            if not is_url:
                raise SetupError("Enter the URL of the repo you created for the backup.")
            args.append(f"--remote={remote}")
        if allow_public:
            args.append("--allow-public")

        def work() -> dict[str, Any]:
            try:
                now = self._json(*args, job=True)
            except SetupError as e:
                if "--allow-public" not in str(e):
                    raise
                refused = SetupError(str(e).split(" Use --allow-public")[0])
                refused.confirm = True  # type: ignore[attr-defined]
                raise refused from None
            return {"message": f"{Path(path).name} is backed up to {now['remote']}.", "result": now}

        return self._start("backup", f"Backing up {Path(path).name}", work)

    # --- registering a repo

    def _register_args(self, source: str, store: str, repo_id: Optional[str]) -> tuple[tuple[str, str, Optional[str]], list[str]]:
        source, _ = check_source(source)
        repo_id = (repo_id or "").strip() or None
        if repo_id and not _ID.fullmatch(repo_id):
            raise SetupError("A repo's id has lower-case letters, digits and '-' only.")
        values = (source, self._mine(store), repo_id)
        return values, [f"--store={store}", *([f"--id={repo_id}"] if repo_id else []), "--", source]

    @staticmethod
    def _named(text: str) -> tuple[Optional[str], Optional[Path]]:
        """(repo id, code folder) as `register` prints them; neither for a URL that is not cloned yet."""
        repo, folder = re.search(r"^store : (\S+)", text, re.M), re.search(r"^repo  : (.+)$", text, re.M)
        return repo.group(1) if repo else None, Path(folder.group(1)) if folder else None

    def _check_idle(self, repo: Optional[str], folder: Optional[Path]) -> None:
        if self.chat.working_in(repo, folder):
            raise SetupBusy("The agent is working in that repo. Register it when the turn has ended.")

    def preview(self, source: str, store: str, repo_id: Optional[str] = None) -> dict[str, Any]:
        self._previewed = None
        values, args = self._register_args(source, store, repo_id)
        text = self._store("register", "--dry-run", *args)
        self._previewed = values
        return {"source": values[0], "store": values[1], "id": values[2], "text": text.strip(), "clone": "would clone" in text,
                "located_only": "(already registered)" in text}

    def register(self, source: str, store: str, repo_id: Optional[str] = None) -> dict[str, Any]:
        values, args = self._register_args(source, store, repo_id)
        if values != self._previewed:
            raise SetupError("Preview these values first.")
        self._check_idle(*self._named(self._store("register", "--dry-run", *args)))

        def work() -> dict[str, Any]:
            code, out, err = self._run([self.roadmaps.binary, "register", *args], self.job_seconds, job=True)
            repo, folder = self._named(out)
            listed = next((s for s in self.roadmaps.stores(fresh=True) if s["id"] == repo), None) if repo else None
            there = bool(listed and folder and listed["path"] and Path(listed["path"]).resolve() == folder.resolve()
                         and "location: recorded" in out)
            if not there:
                raise SetupError(self._why(code, out, err) if code else f"{self.roadmaps.name} did not record the repo:\n{out.strip()}")
            only = "(already registered)" in out
            return {"message": f"{repo} is registered. Pick it in the Console.",
                    "warning": "It is registered, but the check of its specs found problems; see the output." if code else None,
                    "output": "\n".join(t.strip() for t in (out, err) if t.strip())[-OUTPUT_KEPT:],
                    "result": {"repo": repo, "folder": str(folder), "commit": [] if only else [listed["checkout"], str(folder)]}}

        self._previewed = None
        return self._start("register", "Registering a repo", work)

    # --- moving a repo from one store to another

    def _move_args(self, source: str, repo: str, target: str, force: bool) -> tuple[tuple[str, str, str, bool], list[str], Optional[Path]]:
        """(the values, the command's arguments, the repo's code folder). The stores must be the user's own and differ, and the repo must
        be registered in the source."""
        source, target = self._mine(source), self._mine(target)
        if Path(source).resolve() == Path(target).resolve():
            raise SetupError("Pick two different stores.")
        repo = repo.strip()
        if not _ID.fullmatch(repo):
            raise SetupError("Pick a repo of the source store.")
        listed = next((s for s in self.roadmaps.stores(fresh=True) if s["id"] == repo and Path(s["checkout"]).resolve() == Path(source).resolve()), None)
        if listed is None:
            raise SetupError("That repo is not in the source store.")
        args = [f"--from={source}", f"--to={target}", *(["--force"] if force else []), "--", repo]
        return (source, repo, target, bool(force)), args, Path(listed["path"]) if listed["path"] else None

    def preview_move(self, source: str, repo: str, target: str, force: bool = False) -> dict[str, Any]:
        """What `move --dry-run` says. `blocked` when it would not go ahead; the report is then the explanation."""
        self._previewed_move = None
        values, args, _ = self._move_args(source, repo, target, force)
        code, out, err = self._run([self.roadmaps.binary, "move", "--dry-run", *args], QUICK_SECONDS)
        if code and not out.strip():
            raise SetupError(self._why(code, out, err))
        self._previewed_move = values
        return {"source": values[0], "repo": values[1], "target": values[2], "force": values[3], "text": out.strip()[-OUTPUT_KEPT:],
                "command": shlex.join([self.roadmaps.binary, "move", *args]),    # what Move runs, to paste into a terminal
                "blocked": bool(code)}

    def move(self, source: str, repo: str, target: str, force: bool = False) -> dict[str, Any]:
        values, args, folder = self._move_args(source, repo, target, force)
        if values != self._previewed_move:
            raise SetupError("Preview these values first.")
        self._check_idle(values[1], folder)

        def work() -> dict[str, Any]:
            code, out, err = self._run([self.roadmaps.binary, "move", *args], self.job_seconds, job=True)
            there = next((s for s in self.roadmaps.stores(fresh=True) if s["id"] == values[1]), None)
            if code or not (there and Path(there["checkout"]).resolve() == Path(values[2]).resolve()):
                raise SetupError(self._why(code, out, err) if code else f"{self.roadmaps.name} did not move the repo:\n{out.strip()}")
            return {"message": f"{values[1]} is now in {Path(values[2]).name}. Both stores were committed; nothing was pushed.",
                    "output": "\n".join(t.strip() for t in (out, err) if t.strip())[-OUTPUT_KEPT:],
                    "result": {"repo": values[1], "push": [values[2], values[0]]}}

        self._previewed_move = None
        return self._start("move", f"Moving {values[1]} to {Path(values[2]).name}", work)

    # --- the extras: two fixed addresses, never one a client sends

    def examples(self, picked: Optional[list[str]] = None) -> dict[str, Any]:
        """Without `picked`: get the checkout and list its stores. With it: show those stores among the repos."""
        if picked is not None and (not picked or not all(_ID.fullmatch(p) and p != TOOLING_ID for p in picked)):
            raise SetupError("Pick at least one of the examples.")
        self.chat.app_settings.checkouts()
        which = ["--none"] if picked is None else [f"--only={p}" for p in picked]

        def work() -> dict[str, Any]:
            found = self._json("connect", "--json", *which, "--", EXAMPLES_URL, job=True)
            stores = [s for s in found["stores"] if s["id"] != TOOLING_ID]
            if picked is None:
                return {"message": f"The examples are in {found['folder']}. Pick the ones to show.", "result": {"stores": stores}}
            folder = Path(found["folder"])
            if folder.resolve() not in {Path(c["path"]).resolve() for c in self.checkouts()}:  # the user's own checkout is no example
                self.chat.app_settings.add_checkout(folder, example=True)
            skipped = [f"{s['id']}: {s['reason']}" for s in stores if s["state"] == "skipped"]
            return {"message": "The examples can be picked in the Console: " + ", ".join(p for p in picked) + ".", "result": {"stores": stores},
                    "warning": "Left as they were: " + "; ".join(skipped) if skipped else None}

        return self._start("examples", "Getting the example stores", work)

    def source(self) -> dict[str, Any]:
        folder = self.home / "openspec-console"
        if folder.exists():
            raise SetupError(f"{folder} is already there.")

        def work() -> dict[str, Any]:
            folder.parent.mkdir(parents=True, exist_ok=True)
            code, out, err = self._run(["git", "clone", "--", SOURCE_URL, str(folder)], self.job_seconds, job=True)
            if code:
                raise SetupError(self._why(code, out, err))
            return {"message": f"The Console's source is in {folder}."}

        return self._start("source", "Getting the Console's source", work)
