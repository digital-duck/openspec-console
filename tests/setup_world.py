"""A new user's machine for the setup tests: an empty home folder, the real `openspec-store`, and stand-ins for `openspec` and `gh`."""
import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import SQLModel

import openspec_ui.setup as setup
from helpers import settings_for
from openspec_ui.agent.base import FakeAgent
from openspec_ui.api import create_app
from openspec_ui.chat import ChatService
from openspec_ui.config import find_default_command
from openspec_ui.db.repository import SqlRepository
from openspec_ui.db.session import make_engine
from openspec_ui.roadmap import RoadmapTool
from openspec_ui.ui.client import ApiClient
from roadmap_stub import script

OPENSPEC = '''#!{python}
import json, sys
from pathlib import Path
base = Path({base!r}); listed = base / "listed.json"
stores = json.loads(listed.read_text()) if listed.is_file() else {}
args = sys.argv[1:]
if args[:2] == ["store", "register"]:
    stores[args[args.index("--id") + 1]] = args[2]
    listed.write_text(json.dumps(stores))
elif args[:2] == ["store", "list"]:
    print(json.dumps({"stores": [{"id": k, "root": v} for k, v in stores.items()]}))
elif args[0] == "validate" and (base / "invalid").exists():
    sys.exit("spec-x: no scenario")
'''
GH = '''#!{python}
import json, sys
from pathlib import Path
said = Path({base!r}) / "visibility"
if not said.is_file(): sys.exit("not signed in")
print(json.dumps({"visibility": said.read_text()}))
'''


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class SetupWorld:
    def __init__(self, tmp_path, monkeypatch):
        self.base = tmp_path / "machine"
        self.home = self.base / "home"
        self.home.mkdir(parents=True)
        self.binary = find_default_command()
        tools = self.base / "bin"
        tools.mkdir()
        for name, text in (("openspec", OPENSPEC), ("gh", GH)):
            script(tools / name, text.replace("{python}", sys.executable).replace("{base!r}", repr(str(self.base))))
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("PATH", f"{tools}:{Path(sys.executable).parent}:/usr/bin:/bin")
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for name in ("XDG_CONFIG_HOME", "OPENSPEC_UI_WORKTREE_DIR", "ANTHROPIC_MODEL"):
            monkeypatch.delenv(name, raising=False)
        self.gitconfig = "[user]\n\tname = T\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n"
        (self.home / ".gitconfig").write_text(self.gitconfig)
        self.settings = replace(settings_for(tmp_path), store_command=self.binary)
        db = make_engine(self.settings)
        SQLModel.metadata.create_all(db)
        self.repo = SqlRepository(db)
        self.start()

    def start(self, **changes):
        self.settings = replace(self.settings, **changes)
        self.agent = FakeAgent([])
        self.chat = ChatService(self.repo, self.settings, RoadmapTool(self.binary, store_dir=self.settings.store_dirs),
                                runner_factory=lambda: self.agent, sign_in=lambda: None)
        self.http = TestClient(create_app(self.repo, self.settings, self.chat))
        self.http.__enter__()
        self.client = ApiClient("http://engine.test", http=self.http)

    def stop(self):
        self.http.__exit__(None, None, None)

    @property
    def mine(self):
        return self.home / "openspec" / "my-store"

    def listed(self):
        found = self.base / "listed.json"
        return json.loads(found.read_text()) if found.is_file() else {}

    def visibility(self, said):
        (self.base / "visibility").write_text(said)

    def redirect(self, url, folder):
        """Git gets `folder` when asked for `url`: no test reaches the network."""
        self.gitconfig += f'[url "file://{folder}"]\n\tinsteadOf = {url}\n'
        (self.home / ".gitconfig").write_text(self.gitconfig)

    def wait(self):
        end = time.monotonic() + 30
        while time.monotonic() < end:
            job = self.client.setup()["job"]
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the job did not end")

    def create(self, name="my-store"):
        self.client.setup_store(name=name)
        job = self.wait()
        assert job["state"] == "done", job
        return self.home / "openspec" / name

    def code(self, name="app"):
        """A code repo with a local spec."""
        folder = self.home / "projects" / name
        (folder / "openspec" / "specs" / "greeting").mkdir(parents=True)
        (folder / "openspec" / "specs" / "greeting" / "spec.md").write_text("spec")
        git(folder, "init", "-q")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "one")
        return folder

    def register(self, source, store=None):
        store = str(store or self.mine)
        self.client.setup_preview(str(source), store)
        self.client.setup_register(str(source), store)
        return self.wait()

    def bare(self, name="backup"):
        folder = self.base / f"{name}.git"
        git(self.base, "init", "-q", "--bare", str(folder))
        return folder

    def examples(self):
        """What the examples address gives: a checkout with the tooling's store and two others."""
        folder = self.base / "author" / "openspec-store"
        for name, store_id in (("openspec_store", "openspec-store"), ("zinet", "zinet"), ("graflang", "graflang")):
            (folder / name / "openspec").mkdir(parents=True)
            (folder / name / "openspec" / "config.yaml").write_text("schema: spec-driven\n")
            (folder / name / ".openspec-store").mkdir()
            (folder / name / ".openspec-store" / "store.yaml").write_text(f"version: 1\nid: {store_id}\n")
        git(folder, "init", "-q")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "one")
        self.redirect(setup.EXAMPLES_URL, folder)
        return folder
