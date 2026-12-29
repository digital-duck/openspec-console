"""The test evidence audit in the Console: the switch, the report's button and its display. The store command is stubbed."""
import shutil

import pytest
import yaml

import chat_helpers as h
import roadmap_stub as stub
from helpers import open_page
from openspec_ui.ui.client import ApiClient

REPORT = "# Test evidence: add-x\n\n2 scenarios: 1 covered, 0 manual, 1 gaps.\n"


@pytest.fixture
def world(tmp_path):
    w = h.World(tmp_path, [])
    w.client = ApiClient("http://engine.test", http=w.http)
    yield w
    w.stop()


def change(w, name="add-x"):
    return w.base / "demo" / "openspec" / "changes" / name


def document(w, name="add-x"):
    r = w.http.get("/roadmap/document", params={"repo": "demo", "kind": "change", "name": name})
    assert r.status_code == 200, r.text
    return r.json()


def calls(w) -> list[str]:
    log = w.base / "calls.log"
    return [line for line in log.read_text().splitlines() if line.startswith("evidence")] if log.is_file() else []


# --- the switch

def test_a_picked_repo_is_shown_as_audited(world):
    """Covers: app-settings.1"""
    at = open_page(world.client, "settings_page.py", section="agent")
    box = at.multiselect(key="settings_test_evidence")
    assert box.options == ["demo", "nocode"] and box.value == []
    box.set_value(["demo"])
    at.button(key="settings_evidence_save").click().run()
    assert not at.exception and at.multiselect(key="settings_test_evidence").value == ["demo"]
    assert yaml.safe_load(world.chat.app_settings.path.read_text())["test_evidence"] == ["demo"]


@pytest.mark.parametrize("value", ["demo", [1], ["a\nb"], ["-x"]])
def test_what_is_not_a_list_of_repo_names_is_refused(world, value):
    """Covers: app-settings.2"""
    path = world.chat.app_settings.path
    assert world.http.put("/settings", json={"test_evidence": value}).status_code == 422 and not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump({"test_evidence": value})
    path.write_text(text)
    assert "test_evidence" in world.http.get("/settings").json()["error"]
    assert world.http.put("/settings", json={"test_evidence": ["demo"]}).status_code == 422 and path.read_text() == text


def test_no_repo_is_audited_until_chosen(world):
    """Covers: app-settings.3"""
    assert world.http.get("/settings").json()["test_evidence"] == [] and world.chat.app_settings.audited() == []


def test_a_turn_of_an_audited_repo_asks_for_evidence(world):
    """Covers: app-settings.4"""
    world.http.put("/settings", json={"test_evidence": ["demo"]})
    world.send("go")
    world.wait()
    prompt = world.agent.calls[0].prompt
    assert "test evidence audit is on" in prompt and "openspec-store evidence --repo . --change" in prompt


def test_a_turn_of_another_repo_does_not(world):
    """Covers: app-settings.5"""
    world.http.put("/settings", json={"test_evidence": ["other"]})
    world.send("go")
    world.wait()
    assert "evidence" not in world.agent.calls[0].prompt


# --- reading and running the report

@pytest.mark.parametrize("folder", ["add-x", "archive/2026-01-02-add-x"])
def test_the_evidence_of_an_open_or_archived_change_is_returned_without_approval(world, folder):
    """Covers: roadmap-api.1"""
    if folder != "add-x":
        (change(world).parent / "archive").mkdir()
        change(world).rename(change(world, folder))
    (change(world, folder) / "evidence.md").write_text(REPORT)
    world.client.refresh_roadmap("demo")
    found = document(world)
    assert found["evidence"] == {"path": f"changes/{folder}/evidence.md", "text": REPORT}
    assert "evidence" not in [d["label"] for d in found["documents"]]


def test_a_change_without_evidence_has_none(world):
    """Covers: roadmap-api.2"""
    world.client.refresh_roadmap("demo")
    assert document(world)["evidence"] is None


def test_the_report_is_run_for_the_repo_and_change(world):
    """Covers: roadmap-api.3"""
    world.client.refresh_roadmap("demo")
    assert world.client.run_evidence("demo", "add-x") == {"path": str(change(world) / "evidence.md")}
    assert calls(world) == ["evidence --repo=demo --change=add-x"] and "1 covered" in document(world)["evidence"]["text"]


@pytest.mark.parametrize("repo, name", [("unknown", "add-x"), ("demo", "nope"), ("demo", "../add-x"), ("demo", "--all"),
                                        ("demo", "archive")])
def test_an_unknown_repo_or_change_runs_nothing(world, repo, name):
    """Covers: roadmap-api.4"""
    assert world.http.post("/evidence", json={"repo": repo, "change": name}).status_code == 422 and calls(world) == []


@pytest.mark.parametrize("said, shown", [("no code folder is known", "no code folder is known"), ("No such command 'evidence'.", "too old")])
def test_the_tools_reason_is_returned(world, said, shown):
    """Covers: roadmap-api.5"""
    (world.base / "evidence.fail").write_text(said)
    r = world.http.post("/evidence", json={"repo": "demo", "change": "add-x"})
    assert r.status_code == 422 and shown in r.json()["detail"] and not (change(world) / "evidence.md").exists()


# --- the page

def console(w, view="changes", item="add-x"):
    w.client.refresh_roadmap("demo")
    return open_page(w.client, repo="demo", view=view, **({"item": item} if item else {}))


def tabs(at) -> dict:
    return {t.label: t for t in at.tabs}


def inside(tab) -> str:
    return " | ".join(e.value for kind in ("subheader", "markdown") for e in getattr(tab, kind))


def buttons(at) -> list[str]:
    return [b.key for b in at.button if b.key]


def test_evidence_alone_gets_a_review_tab_without_approval(world):
    """Covers: roadmap-page.1"""
    (change(world) / "evidence.md").write_text(REPORT)
    tab = tabs(console(world))["review"]
    assert [s.value for s in tab.subheader] == ["Test evidence"] and "1 covered" in inside(tab)
    assert "# Test evidence: add-x" not in inside(tab) and not tab.button and "Not written yet" not in str([c.value for c in tab.caption])


def test_a_review_comes_before_the_evidence(world):
    """Covers: roadmap-page.2"""
    (change(world) / "evidence.md").write_text(REPORT)
    (change(world) / "review.md").write_text("The review text.\n")
    tab = tabs(console(world))["review"]
    shown = [e.value for e in tab.markdown]
    assert any(k.startswith("doc_approve_demo_add-x_review") for k in [b.key for b in tab.button])
    assert shown.index("The review text.") < next(i for i, v in enumerate(shown) if "1 covered" in v)


def test_without_either_there_is_no_review_tab(world):
    """Covers: roadmap-page.3"""
    assert "review" not in tabs(console(world))


def test_the_button_runs_the_report_and_shows_it(world):
    """Covers: roadmap-page.4"""
    at = console(world)
    at.button(key="run_evidence").click().run()
    assert not at.exception and calls(world) == ["evidence --repo=demo --change=add-x"]
    assert "Test evidence written to" in at.success[0].value and "1 covered" in inside(tabs(at)["review"])
    (world.base / "evidence.fail").write_text("no code folder is known")
    at.button(key="run_evidence").click().run()
    assert "no code folder is known" in at.error[0].value


@pytest.mark.parametrize("view, item", [("milestones", None), ("specs", None), ("decisions", None)])
def test_other_views_have_no_button(world, view, item):
    """Covers: roadmap-page.5"""
    at = console(world, view, item)
    assert "run_evidence" not in buttons(at)


def test_without_a_created_change_there_is_no_button(world):
    """Covers: roadmap-page.5"""
    shutil.rmtree(change(world))
    (world.base / "demo" / "openspec" / "milestones.yaml").write_text(stub.PLAN)
    assert "run_evidence" not in buttons(console(world, item="add-y"))
