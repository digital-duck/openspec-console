"""Setting up stores and repos through the engine, with the real `openspec-store` in a temporary home folder."""
import shlex
import threading
import time

import pytest
import yaml

import openspec_ui.setup as setup
from openspec_ui.ui.client import ApiError
from setup_world import SetupWorld, git

TOKEN = "s3cr3t-token"


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = SetupWorld(tmp_path, monkeypatch)
    yield w
    w.stop()


def refused(call, *args, status=400, **kw):
    with pytest.raises(ApiError) as e:
        call(*args, **kw)
    assert e.value.status == status, e.value.message
    return e.value.message


def repos(world):
    return {r["value"]: r for r in world.client.roadmap_repos(fresh=True)}


# --- stores

def test_a_new_user_creates_a_store_and_it_is_in_use_at_once(world):
    assert world.client.setup()["stores"] == [] and world.client.setup()["default_name"] == "my-store"
    world.create()
    assert (world.mine / "store.registry.yaml").is_file() and git(world.mine, "rev-list", "--count", "HEAD") == "1"
    assert [(s["name"], s["source"], s["example"]) for s in world.client.setup()["stores"]] == [("my-store", "page", False)]
    assert yaml.safe_load(world.settings.settings_file.read_text()) == {"checkouts": [{"path": str(world.mine), "example": False}]}
    assert world.client.roadmap_repos() == []
    world.stop()
    world.start()  # it is kept across a restart
    assert [s["name"] for s in world.client.setup()["stores"]] == ["my-store"]


@pytest.mark.parametrize("name", ["../x", "a/b", ".hidden", "-rf", "a b", "/tmp/x"])
def test_a_store_name_is_only_a_name(world, name):
    assert "name" in refused(world.client.setup_store, name=name) and not (world.home / "openspec").exists()


def test_a_taken_folder_is_said(world):
    world.create()
    world.client.setup_store(name="my-store")
    job = world.wait()
    assert job["state"] == "failed" and "not empty" in job["message"]


def test_a_store_is_connected_from_a_url(world):
    author = world.examples()
    world.redirect("git@github.com:me/stores.git", author)
    world.client.setup_store(source="git@github.com:me/stores.git")
    job = world.wait()
    assert job["state"] == "done", job
    assert {"zinet", "graflang"} <= set(repos(world)) and world.client.setup()["stores"][0]["path"] == str(world.home / "openspec" / "stores")


def test_the_environment_keeps_its_checkouts(world):
    folder = world.create("first")
    world.stop()
    world.settings.settings_file.unlink()
    world.start(store_dirs=(folder,))
    world.create("second")
    assert [(s["name"], s["source"]) for s in world.client.setup()["stores"]] == [("first", "environment"), ("second", "page")]
    tool = world.client.roadmap_tool()
    assert tool["store_dirs"] == [str(folder)] and tool["added_dirs"] == [str(world.home / "openspec" / "second")]


def test_a_broken_settings_file_stops_before_anything_is_made(world):
    world.settings.settings_file.write_text("checkouts: nope\n")
    world.http.post("/setup/store", json={"name": "my-store"})
    assert not world.mine.exists() and world.settings.settings_file.read_text() == "checkouts: nope\n"


# --- registering

def test_a_folder_is_previewed_and_registered(world):
    world.create()
    code = world.code()
    shown = world.client.setup_preview(str(code), str(world.mine))
    assert "openspec/specs/greeting" in shown["text"] and not shown["clone"] and (code / "openspec" / "specs").is_dir()
    world.client.setup_register(str(code), str(world.mine))
    job = world.wait()
    assert job["state"] == "done" and job["warning"] is None and job["result"]["commit"] == [str(world.mine), str(code)]
    assert repos(world)["app"]["path"] == str(code) and (world.mine / "app" / "openspec" / "specs" / "greeting" / "spec.md").is_file()
    assert (code / "openspec" / "config.yaml").read_text().startswith("store: app")


def test_registering_needs_a_preview_of_the_same_values(world):
    world.create()
    code, other = world.code(), world.code("other")
    assert "Preview" in refused(world.client.setup_register, str(code), str(world.mine))
    world.client.setup_preview(str(other), str(world.mine))
    assert "Preview" in refused(world.client.setup_register, str(code), str(world.mine))
    assert (code / "openspec" / "specs").is_dir() and world.listed() == {}


def test_a_url_is_cloned_and_registered(world):
    world.create()
    world.redirect("https://github.com/me/app.git", world.code())
    shown = world.client.setup_preview("https://github.com/me/app.git", str(world.mine))
    assert shown["clone"] and world.listed() == {}
    world.client.setup_register("https://github.com/me/app.git", str(world.mine))
    job = world.wait()
    assert job["state"] == "done", job
    assert repos(world)["app"]["path"] == str(world.home / "openspec" / "worktree" / "app")


def test_a_running_turn_blocks_registering(world):
    world.create()
    code = world.code()
    assert world.register(code)["state"] == "done"
    world.client.setup_preview(str(code), str(world.mine))
    live = world.chat._live("app")
    live.running, live.folder = True, code
    assert "working in that repo" in refused(world.client.setup_register, str(code), str(world.mine), status=409)
    live.repo = "another"  # the same folder under another name
    assert "working in that repo" in refused(world.client.setup_register, str(code), str(world.mine), status=409)
    live.running = False
    world.client.setup_register(str(code), str(world.mine))
    job = world.wait()
    assert job["state"] == "done" and job["result"]["commit"] == []  # known already: only its place was recorded


def test_registered_with_a_failing_check_is_a_warning(world):
    world.create()
    (world.base / "invalid").touch()
    job = world.register(world.code())
    assert job["state"] == "done" and "found problems" in job["warning"] and "no scenario" in job["output"] and "app" in repos(world)


def test_a_repo_of_another_store_is_refused_with_its_name(world):
    first, second = world.create("first"), world.create("second")
    code = world.code()
    assert world.register(code, first)["state"] == "done"
    assert str(first) in refused(world.client.setup_preview, str(code), str(second))


def test_only_a_store_in_use_is_a_target(world):
    world.create()
    assert "Pick one" in refused(world.client.setup_preview, str(world.code()), str(world.home))


# --- what is refused

@pytest.mark.parametrize("url", [f"https://{TOKEN}@github.com/me/app", f"https://me:{TOKEN}@github.com/me/app", f"ssh://git:{TOKEN}@github.com/me/app"])
def test_a_secret_in_a_url_is_refused_and_never_repeated(world, url, caplog):
    world.create()
    said = [refused(world.client.setup_store, source=url), refused(world.client.setup_preview, url, str(world.mine)),
            refused(world.client.setup_backup, str(world.mine), url)]
    assert all("Leave it out" in s for s in said) and TOKEN not in str(said) + caplog.text + str(world.client.setup())


@pytest.mark.parametrize("value", ["--remove", "-x", "relative/folder", "", "file:///etc", "ext::sh -c id", "http://github.com/a/b", "https://-oProxy/x", "/no/such/folder"])
def test_values_that_are_neither_a_folder_nor_a_repo_url(world, value):
    world.create()
    refused(world.client.setup_preview, value, str(world.mine))
    refused(world.client.setup_store, source=value)


def test_settings_cannot_add_a_checkout(world):
    world.http.put("/settings", json={"checkouts": [{"path": "/tmp"}], "effort": "high"})
    assert yaml.safe_load(world.settings.settings_file.read_text()) == {"effort": "high"}


# --- backup

def test_a_store_is_backed_up_to_a_private_repo(world):
    world.create()
    world.register(world.code())
    before = world.client.setup_backups()[0]
    assert not before["backed_up"] and before["remote"] is None and "app/openspec/specs/greeting/spec.md" in before["uncommitted"]
    world.visibility("PRIVATE")
    world.redirect("git@github.com:me/my-store.git", world.bare())
    world.client.setup_backup(str(world.mine), "git@github.com:me/my-store.git")
    job = world.wait()
    assert job["state"] == "done", job
    assert world.client.setup_backups()[0]["backed_up"] and git(world.base / "backup.git", "rev-parse", "main") == git(world.mine, "rev-parse", "HEAD")


@pytest.mark.parametrize("said, why", [("PUBLIC", "is public"), (None, "could not find out")])
def test_a_repo_not_known_to_be_private_is_asked_about(world, said, why):
    world.create()
    if said:
        world.visibility(said)
    bare = world.bare()
    world.redirect("git@github.com:me/my-store.git", bare)
    world.client.setup_backup(str(world.mine), "git@github.com:me/my-store.git")
    job = world.wait()
    assert job["state"] == "failed" and job["confirm"] and why in job["message"] and "--allow" not in job["message"]
    assert git(bare, "branch") == ""
    world.client.setup_backup(str(world.mine), "git@github.com:me/my-store.git", allow_public=True)
    assert world.wait()["state"] == "done" and "main" in git(bare, "branch")


# --- the extras

def test_examples_are_shown_only_when_picked_and_are_no_target(world):
    world.create()
    world.examples()
    world.client.setup_examples()
    job = world.wait()
    assert [s["id"] for s in job["result"]["stores"]] == ["graflang", "zinet"] and world.listed() == {}
    assert [s["name"] for s in world.client.setup()["stores"]] == ["my-store"]
    refused(world.client.setup_examples, [])
    refused(world.client.setup_examples, ["openspec-store"])
    world.client.setup_examples(["zinet"])
    assert world.wait()["state"] == "done" and set(repos(world)) == {"zinet"}
    folder = str(world.home / "openspec" / "openspec-store")
    assert {s["path"]: s["example"] for s in world.client.setup()["stores"]} == {str(world.mine): False, folder: True}
    assert "somebody else" in refused(world.client.setup_preview, str(world.code()), folder)
    assert [b["name"] for b in world.client.setup_backups()] == ["my-store"]


def test_the_source_is_cloned_once(world):
    world.redirect(setup.SOURCE_URL, world.code("console"))
    world.client.setup_source()
    assert world.wait()["state"] == "done" and (world.home / "openspec" / "openspec-console" / ".git").is_dir()
    assert "already there" in refused(world.client.setup_source)


# --- jobs

@pytest.fixture
def service(world):
    s = setup.SetupService(world.chat.roadmaps, world.chat)
    yield s
    s.shutdown()


def ended(service):
    service._thread.join(20)
    return service._job


def test_one_job_at_a_time(service):
    go = threading.Event()
    service._start("x", "Slow", lambda: go.wait(10) and {})
    with pytest.raises(setup.SetupBusy):
        service._start("x", "Second", dict)
    go.set()
    assert ended(service)["state"] == "done"
    service._start("x", "Third", dict)
    assert ended(service)["state"] == "done"


def slow(service):
    return lambda: {"result": service._run(["sh", "-c", "sleep 30 & sleep 30"], service.job_seconds, job=True)}


def test_a_job_past_its_limit_is_ended_with_its_children(service):
    service.job_seconds = 0.3
    began = time.monotonic()
    service._start("x", "Slow", slow(service))
    job = ended(service)
    assert job["state"] == "failed" and "did not finish" in job["message"] and time.monotonic() - began < 10


def test_shutting_down_ends_the_job(service):
    service._start("x", "Slow", slow(service))
    while service._process is None:
        time.sleep(0.01)
    began = time.monotonic()
    service.shutdown()
    ended(service)
    assert not service._thread.is_alive() and time.monotonic() - began < 10


def test_an_unexpected_error_ends_the_job(service):
    service._start("x", "Broken", lambda: 1 / 0)
    job = ended(service)
    assert job["state"] == "failed" and "log" in job["message"]


def test_git_cannot_ask(service):
    code, out, _ = service._run(["sh", "-c", "echo $GIT_TERMINAL_PROMPT; read x || echo closed"], 5)
    assert out.split() == ["0", "closed"]


def test_an_older_store_command_is_said(world, tmp_path):
    from roadmap_stub import script
    world.chat.roadmaps.binary = script(tmp_path / "old", "#!/bin/sh\necho \"Error: No such command 'setup'.\" >&2; exit 2\n")
    world.client.setup_store(name="x")
    assert "too old" in world.wait()["message"]


# --- moving a repo from one store to another

def two_stores(world, visibility="PRIVATE"):
    """`my-store` holding `app`, and `team` with an `origin`, so the command can ask what the target is."""
    first = world.create("my-store")
    team = world.create("team")
    git(team, "remote", "add", "origin", "https://github.com/o/team")
    world.visibility(visibility)
    code = world.code()
    assert world.register(code, first)["state"] == "done"
    for store in (first, team):
        git(store, "add", "-A")
        git(store, "commit", "-qm", "registered", "--allow-empty")
    return first, team


def moved_to(world):
    return {r["value"]: r["checkout_name"] for r in world.client.roadmap_repos(fresh=True)}


def test_a_move_to_a_private_store_is_previewed_then_done(world):
    first, team = two_stores(world)
    shown = world.client.setup_move_preview(str(first), "app", str(team))
    assert not shown["blocked"] and "not checked" in shown["text"] and "would copy" in shown["text"]
    command = shlex.split(shown["command"])                             # the real move, not the dry run
    assert command[1:] == ["move", f"--from={first}", f"--to={team}", "--", "app"]
    assert moved_to(world) == {"app": "my-store"}                       # a preview changes nothing
    world.client.setup_move(str(first), "app", str(team))
    job = world.wait()
    assert job["state"] == "done", job
    assert job["result"]["push"] == [str(team), str(first)] and "nothing was pushed" in job["message"]
    assert moved_to(world) == {"app": "team"} and (team / "app" / "openspec").is_dir() and not (first / "app").exists()
    assert git(team, "log", "-1", "--format=%s") == "app: move: from my-store"


def test_a_public_target_blocks_and_force_lets_it_through(world):
    first, team = two_stores(world, "PUBLIC")
    shown = world.client.setup_move_preview(str(first), "app", str(team))          # the repo has no url: not shown to be public
    assert shown["blocked"] and "blocked" in shown["text"]
    refused(world.client.setup_move, str(first), "app", str(team), force=True)     # previewed without force
    forced = world.client.setup_move_preview(str(first), "app", str(team), True)
    assert not forced["blocked"] and forced["force"] and "--force" in shlex.split(forced["command"])
    world.client.setup_move(str(first), "app", str(team), True)
    assert world.wait()["state"] == "done" and moved_to(world) == {"app": "team"}
    assert "--force" in git(team, "log", "-1", "--format=%b")


def test_a_move_needs_its_own_preview(world):
    first, team = two_stores(world)
    assert "Preview" in refused(world.client.setup_move, str(first), "app", str(team))
    world.client.setup_move_preview(str(first), "app", str(team))
    assert "Preview" in refused(world.client.setup_move, str(first), "app", str(team), force=True)
    world.client.setup_move(str(first), "app", str(team))                          # the previewed values
    world.wait()
    assert "Preview" in refused(world.client.setup_move, str(team), "app", str(first))      # a preview is used once


def test_a_move_takes_the_users_own_stores_only(world):
    first, team = two_stores(world)
    assert "different" in refused(world.client.setup_move_preview, str(first), "app", str(first))
    assert "stores in use" in refused(world.client.setup_move_preview, str(first), "app", str(world.home / "elsewhere"))
    assert "not in the source" in refused(world.client.setup_move_preview, str(team), "app", str(first))
    assert "repo of the source" in refused(world.client.setup_move_preview, str(first), "--help", str(team))
    world.examples()
    world.client.setup_examples()
    world.wait()
    world.client.setup_examples(["zinet"])
    world.wait()
    shared = str(world.home / "openspec" / "openspec-store")
    assert "somebody else" in refused(world.client.setup_move_preview, str(first), "app", shared)
    assert moved_to(world)["app"] == "my-store"


def test_a_move_waits_for_the_agent(world):
    first, team = two_stores(world)
    world.client.setup_move_preview(str(first), "app", str(team))
    world.chat.working_in = lambda repo, folder: True
    assert "agent is working" in refused(world.client.setup_move, str(first), "app", str(team), status=409)
    assert moved_to(world) == {"app": "my-store"}


def test_an_older_store_command_without_move_is_said(world, tmp_path):
    from roadmap_stub import script
    first, team = two_stores(world)
    real = world.chat.roadmaps.binary                    # old only in having no `move`
    world.chat.roadmaps.binary = script(tmp_path / "old", f"#!/bin/sh\n[ \"$1\" = move ] && {{ echo \"Error: No such command 'move'.\" >&2; exit 2; }}\nexec {real} \"$@\"\n")
    assert "too old" in refused(world.client.setup_move_preview, str(first), "app", str(team))
