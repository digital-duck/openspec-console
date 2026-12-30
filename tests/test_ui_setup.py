"""The setup part of the Settings page, and the links to it, over the real engine API."""
import pytest

from helpers import open_page
from setup_world import SetupWorld, git


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = SetupWorld(tmp_path, monkeypatch)
    yield w
    w.stop()


def text(at):
    return " | ".join(str(getattr(e, "value", "")) + str(getattr(e, "body", "")) for kind in ("markdown", "caption", "error", "success", "info", "warning", "code")
                      for e in getattr(at, kind)) + " | ".join(e.label for e in at.expander)


def settings(world):
    return open_page(world.client, "settings_page.py", section="store")


def click(at, label):
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception, at.exception
    return at


def test_a_new_user_is_told_to_start_with_a_store_and_makes_one(world):
    at = settings(world)
    assert "Start here" in text(at) and at.text_input(key="setup_name").value == "my-store"
    assert "setup_repo" not in [t.key for t in at.text_input]  # nothing to register into yet
    click(at, "Create")
    world.wait()
    at = settings(world)
    assert "Created" in text(at) and str(world.mine) in at.success[0].value.replace("\\", "") and "is not backed up: no remote" in text(at)
    assert at.selectbox(key="setup_store").value == str(world.mine)  # the only one


def test_another_name(world):
    at = settings(world)
    at.text_input(key="setup_name").set_value("specs")
    click(at, "Create")
    world.wait()
    assert (world.home / "openspec" / "specs" / "README.md").is_file() and not world.mine.exists()


def test_a_repo_is_previewed_then_registered(world):
    world.create()
    code = world.code()
    at = settings(world)
    assert "Register" not in [b.label for b in at.button]
    at.text_input(key="setup_repo").set_value(str(code))
    click(at, "Preview")
    assert "openspec/specs/greeting" in text(at) and (code / "openspec" / "specs").is_dir()
    click(at, "Register")
    world.wait()
    at = settings(world)
    assert "app is registered" in text(at) and "Commit the store first" in text(at) and str(code) in text(at)


def test_a_refusal_is_shown(world):
    world.create()
    at = settings(world)
    at.text_input(key="setup_repo").set_value("nowhere")
    click(at, "Preview")
    assert "full folder path" in text(at) and "Register" not in [b.label for b in at.button]


def test_with_two_stores_none_is_preselected(world):
    world.create("one")
    world.create("two")
    at = settings(world)
    assert at.selectbox(key="setup_store").value is None
    at.text_input(key="setup_repo").set_value(str(world.code()))
    click(at, "Preview")
    assert "Pick a store" in text(at)


def test_a_public_repo_needs_a_second_yes(world):
    world.create()
    world.visibility("PUBLIC")
    bare = world.bare()
    world.redirect("git@github.com:me/s.git", bare)
    at = settings(world)
    assert not at.checkbox
    at.text_input(key="setup_remote_0").set_value("git@github.com:me/s.git")
    click(at, "Push")
    world.wait()
    at = settings(world)
    assert "is public" in text(at) and git(bare, "branch") == ""
    at.text_input(key="setup_remote_0").set_value("git@github.com:me/s.git")
    at.checkbox(key="setup_public_0").check()
    click(at, "Push")
    world.wait()
    assert "is backed up to" in text(settings(world)) and "main" in git(bare, "branch")


def test_the_extras_are_optional_and_nothing_is_preselected(world):
    world.create()
    world.examples()
    at = settings(world)
    assert "Not needed to work with your own repos." in text(at) and not at.multiselect
    click(at, "Get the example stores")
    world.wait()
    at = settings(world)
    assert at.multiselect(key="setup_picked").value == [] and at.multiselect(key="setup_picked").options == ["graflang", "zinet"]
    at.multiselect(key="setup_picked").set_value(["zinet"]).run()
    click(at, "Show")
    world.wait()
    at = settings(world)
    assert set(world.listed()) == {"zinet"} and at.selectbox(key="setup_store").options == ["my-store"]


def links(at):
    return [e.proto.label for e in at.get("page_link")]


@pytest.mark.parametrize("page", [None, "console_page.py"])
@pytest.mark.parametrize("store", [False, True])
def test_an_empty_console_points_to_the_setup(world, page, store):
    if store:
        world.create()
    at = open_page(world.client, page)
    link = next(e.proto for e in at.get("page_link") if "Settings" in e.proto.label)
    assert "section=store" in link.query_string


@pytest.mark.parametrize("page", [None, "console_page.py"])
def test_with_a_repo_the_pages_do_not(world, page):
    world.create()
    assert world.register(world.code())["state"] == "done"
    at = open_page(world.client, page)
    assert not any("Settings" in label for label in links(at)) and "No repo is registered" not in text(at)


# --- moving a repo

def two_stores(world, visibility="PRIVATE"):
    first, team = world.create("my-store"), world.create("team")
    git(team, "remote", "add", "origin", "https://github.com/o/team")
    world.visibility(visibility)
    assert world.register(world.code(), first)["state"] == "done"
    for store in (first, team):
        git(store, "add", "-A")
        git(store, "commit", "-qm", "registered", "--allow-empty")
    return first, team


def press(at, key):
    at.button(key=key).click().run()
    assert not at.exception, at.exception
    return at


def pick(at, source, repo, target):
    at.selectbox(key="move_source").select(str(source)).run()
    at.selectbox(key="move_repo").select(repo).run()
    at.selectbox(key="move_target").select(str(target)).run()
    return at


def test_moving_is_offered_with_two_stores_only(world):
    world.create()
    assert "Move a repo" not in text(settings(world))
    world.create("team")
    at = settings(world)
    assert "Move a repo" in text(at) and not at.toggle(key="move_force").value
    assert at.selectbox(key="move_repo").options == []                     # nothing until a source store is picked


def test_a_repo_is_previewed_then_moved(world):
    first, team = two_stores(world)
    at = pick(settings(world), first, "app", team)
    assert at.selectbox(key="move_target").options == ["team"] and at.selectbox(key="move_repo").options == ["app"]
    assert "Move" not in [b.label for b in at.button]
    press(at, "move_preview_go")
    assert "not checked" in text(at) and "Move" in [b.label for b in at.button]
    press(at, "move_go")
    world.wait()
    at = settings(world)
    assert "app is now in team" in text(at) and "nothing was pushed" in text(at) and str(team) in text(at)
    assert (team / "app" / "openspec").is_dir() and not at.toggle(key="move_force").value


def test_a_blocked_move_needs_the_force_toggle(world):
    first, team = two_stores(world, "PUBLIC")
    at = pick(settings(world), first, "app", team)
    press(at, "move_preview_go")
    assert "would not go ahead" in text(at) and "Move" not in [b.label for b in at.button]
    at.toggle(key="move_force").set_value(True).run()
    assert "Preview again" in text(at) and "Move" not in [b.label for b in at.button]      # the preview was for another choice
    press(at, "move_preview_go")
    assert "would not go ahead" not in text(at) and "Move" in [b.label for b in at.button]
    press(at, "move_go")
    assert world.wait()["state"] == "done" and (team / "app").is_dir()
    assert not settings(world).toggle(key="move_force").value                    # forced once, not kept on


def test_changing_a_choice_after_the_preview_asks_for_another(world):
    first, team = two_stores(world)
    third = world.create("third")
    at = pick(settings(world), first, "app", team)
    press(at, "move_preview_go")
    at.selectbox(key="move_target").select(str(third)).run()
    assert "Preview again" in text(at) and "Move" not in [b.label for b in at.button]
