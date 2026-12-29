"""The board's data: fresh roadmap files, stages, summaries, artifacts and the marks of running turns."""
import asyncio
import os
import shutil
import threading

import pytest

import chat_helpers as h
import roadmap_stub as stub
from clone_world import CloneWorld
from openspec_ui.agent.base import finished
from openspec_ui.board import Board, stage, summary, with_turns
from openspec_ui.roadmap import RoadmapError, RoadmapTool

BAD_PLAN = "milestones: [{id: a}, {id: a}]\n"


@pytest.fixture
def base(tmp_path):
    folder = tmp_path / "stores"
    folder.mkdir()
    stub.make_store(folder)
    return folder


@pytest.fixture
def tool(base):
    return RoadmapTool(stub.graph_store(base))


@pytest.fixture
def board(base, tool):
    return Board(tool, stub.openspec(base))


def refreshes(base, repo="demo") -> int:
    """How often the command wrote this repo's roadmap."""
    log = base / "calls.log"
    return log.read_text().splitlines().count(f"roadmap --repo={repo}") if log.is_file() else 0


def target(base, repo="demo"):
    return base / repo / "openspec" / "roadmap.graph.yaml"


def cards(answer, repo="demo") -> dict:
    return {c["change"]: c for c in answer["changes"] if c["repo"] == repo}


# --- fresh roadmap files

def test_a_missing_roadmap_is_generated_and_then_left_alone(base, board):
    """Covers: change-board.16"""
    board.read()
    assert target(base).is_file() and refreshes(base) == 1
    board.read()
    assert refreshes(base) == 1


def test_each_kind_of_edit_causes_one_refresh(base, board):
    """Covers: change-board.15, change-board.17"""
    changes = base / "demo" / "openspec" / "changes"
    stub.make_change(base, "add-y", "- [ ] one\n- [ ] two\n")
    stub.make_change(base, "add-z", "- [ ] one\n")
    assert cards(board.read())["add-y"]["stage"] == "ready"
    (changes / "add-y" / "tasks.md").write_text("- [x] one\n- [ ] two\n")
    assert cards(board.read())["add-y"]["tasks"] == {"done": 1, "total": 2} and refreshes(base) == 2
    (changes / "archive").mkdir()
    (changes / "add-y").rename(changes / "archive" / "2026-01-02-add-y")
    card = cards(board.read())["add-y"]
    assert (card["stage"], card["archived_on"]) == ("archived", "2026-01-02") and refreshes(base) == 3
    shutil.rmtree(changes / "add-z")
    assert "add-z" not in cards(board.read()) and refreshes(base) == 4
    (base / "demo" / "openspec" / "milestones.yaml").write_text(stub.PLAN)
    board.read()
    board.read()
    assert refreshes(base) == 5


def test_after_a_restart_only_an_out_of_date_roadmap_is_refreshed(base, board):
    """Covers: change-board.16"""
    board.read()
    Board(RoadmapTool(board.roadmaps.binary)).read()
    assert refreshes(base) == 1
    tasks = base / "demo" / "openspec" / "changes" / "add-x" / "tasks.md"
    later = target(base).stat().st_mtime + 5
    os.utime(tasks, (later, later))
    Board(RoadmapTool(board.roadmaps.binary)).read()
    assert refreshes(base) == 2


def test_a_file_saved_during_a_refresh_is_noticed_at_the_next_check(base, tool, board, monkeypatch):
    real = tool._graph_store

    def slow(repo, *args):
        out = real(repo, *args)
        if not (base / "demo" / "openspec" / "changes" / "add-late").is_dir():
            stub.make_change(base, "add-late", "- [ ] one\n")  # after the command read the files
            target(base).touch()  # the roadmap is still the newer file
        return out

    monkeypatch.setattr(tool, "_graph_store", slow)
    assert "add-late" not in cards(board.read())
    assert "add-late" in cards(board.read())


def test_a_failed_refresh_is_not_repeated_until_a_file_changes(base, board):
    """Covers: change-board.20, change-board.21"""
    board.read()
    plan = base / "demo" / "openspec" / "milestones.yaml"
    plan.write_text(BAD_PLAN)
    for _ in range(2):
        answer = board.read()
        reasons = {p["repo"]: p["reason"] for p in answer["problems"]}
        assert "repeated milestone id" in reasons["demo"] and "add-x" in cards(answer)  # its last roadmap is still shown
        assert refreshes(base) == 2
    plan.write_text(stub.PLAN)
    assert "demo" not in [p["repo"] for p in board.read()["problems"]] and refreshes(base) == 3


def test_a_refresh_or_snapshot_made_elsewhere_is_not_repeated(base, tool, board):
    tool.refresh("demo")
    board.read()
    assert refreshes(base) == 1
    stub.make_change(base, "add-y", "- [ ] one\n")
    tool.snapshot("demo", "mvp-1")
    assert "add-y" in cards(board.read()) and refreshes(base) == 1


def test_a_manual_refresh_that_fails_still_raises(base, tool):
    (base / "demo" / "openspec" / "milestones.yaml").write_text(BAD_PLAN)
    with pytest.raises(RoadmapError, match="repeated milestone id"):
        tool.refresh("demo")


def test_the_repo_list_may_be_older_for_the_board(tool, monkeypatch):
    asked, real = [], tool._locations
    monkeypatch.setattr(tool, "_locations", lambda folder: asked.append(folder) or real(folder))
    clock = [100.0]
    monkeypatch.setattr("openspec_ui.roadmap.time.monotonic", lambda: clock[0])
    tool.stores()
    clock[0] += 30
    tool.stores(max_age=60)
    assert len(asked) == 1
    tool.stores()  # everyone else still asks after 3 seconds
    assert len(asked) == 2


# --- stages and cards

@pytest.mark.parametrize("state, done, total, expected", [
    ("active", 0, 0, "planning"), ("active", 0, 6, "ready"), ("active", 4, 11, "in_progress"),
    ("complete", 3, 3, "complete"), ("archived", 2, 3, "archived"), ("planned", 0, 0, None)])
def test_stage(state, done, total, expected):
    """Covers: change-board.1, change-board.2, change-board.3, change-board.4"""
    assert stage(state, {"done": done, "total": total}) == expected


def test_a_change_with_no_task_is_in_planning(base, board):
    """Covers: change-board.1"""
    stub.make_change(base, "no-file")
    stub.make_change(base, "no-task", "# Tasks\n\nNothing to do yet.\n")
    found = cards(board.read())
    assert [found[n]["stage"] for n in ("no-file", "no-task")] == ["planning", "planning"]


def test_a_planned_change_is_not_on_the_board(base, board):
    """Covers: change-board.5"""
    (base / "demo" / "openspec" / "milestones.yaml").write_text(stub.PLAN)
    assert list(cards(board.read())) == ["add-x"]


@pytest.mark.parametrize("why, expected", [
    ("Use **all** of `x_y` and [the docs](https://x.y/z).", "Use all of x_y and the docs."),
    ("One line\nand the next.\n\nAnother paragraph.", "One line and the next."),
    ("- first\n- second", "first second"),
    ("2 * 3 * 4 and *so* on", "2 * 3 * 4 and so on"),
    ("<b>bold</b> items[0]", "<b>bold</b> items[0]"),
    ("<!-- a note -->\nReal.", "Real."),
    ("```\ncode\n```\nText.", "Text."),
    ("", None)])
def test_summary(why, expected):
    """Covers: change-board.6, change-board.8"""
    assert summary(f"# Proposal\n\n## Why\n\n{why}\n\n## What Changes\n\n- No.\n") == expected


def test_a_long_summary_is_cut_at_a_word():
    text = summary("## Why\n\n" + "word " * 100)
    assert len(text) <= 243 and text.endswith("word...")


def test_a_proposal_without_why_has_no_summary():
    assert summary("# Proposal\n\nJust text.\n") is None


def test_a_change_without_a_proposal_has_no_summary(base, board):
    """Covers: change-board.7"""
    stub.make_change(base, "add-y", "- [ ] one\n", why="Because.")
    found = cards(board.read())
    assert found["add-y"]["summary"] == "Because." and found["add-x"]["summary"] is None


def test_a_recorded_path_outside_the_store_is_not_read(base, board):
    stub.make_change(base, "add-y", "- [ ] one\n", why="Because.")
    (base / "secret.md").write_text("## Why\n\nSecret.\n")
    board.read()
    path = target(base)
    path.write_text(path.read_text().replace("changes/add-y/proposal.md", "../../secret.md"))
    found = cards(board.read())
    assert found["add-y"]["summary"] is None and "add-x" in found


def test_an_unreadable_roadmap_is_a_problem_of_its_repo_only(base, board):
    (base / "added.txt").write_text("other")
    stub.make_change(base, "add-o", "- [ ] one\n", repo="other")
    board.read()
    target(base).write_text("not: [a roadmap")
    answer = board.read()
    assert "demo" in [p["repo"] for p in answer["problems"]] and "add-o" in cards(answer, "other")


# --- artifacts of a change in Planning

def states(answer, change):
    chain = cards(answer)[change]["artifacts"]
    return chain and {a["label"]: a["state"] for a in chain}


def asked(base):
    log = base / "status.log"
    return log.read_text().split() if log.is_file() else []


def test_artifacts_say_what_is_next(base, board):
    """Covers: change-board.9"""
    stub.make_change(base, "new")
    stub.make_change(base, "no-specs", why="Because.")
    (base / "demo" / "openspec" / "changes" / "no-specs" / ".openspec.yaml").write_text("skip_specs: true\n")
    answer = board.read()
    assert states(answer, "new") == {"Proposal": "next", "Specs": "waiting", "Design": "waiting", "Tasks": "waiting"}
    assert states(answer, "no-specs") == {"Proposal": "written", "Specs": "skipped", "Design": "next", "Tasks": "waiting"}
    assert states(answer, "add-x") is None  # past planning


def test_artifacts_are_asked_for_again_only_after_an_edit(base, board):
    stub.make_change(base, "new")
    board.read()
    board.read()
    assert asked(base) == ["new"]
    stub.make_change(base, "new", why="Because.")
    assert states(board.read(), "new")["Proposal"] == "written" and asked(base) == ["new", "new"]


def test_without_an_answer_the_card_is_shown_without_artifacts(base, tool, board):
    """Covers: change-board.10"""
    stub.make_change(base, "broken")
    stub.make_change(base, "new")
    answer = board.read()
    assert states(answer, "broken") is None and states(answer, "new")
    answer = Board(tool, str(base / "absent")).read()
    assert states(answer, "new") is None and cards(answer)["new"]["stage"] == "planning"


# --- running turns

@pytest.fixture
def make(tmp_path):
    worlds = []

    def build(kind, *turns, **kw):
        worlds.append(kind(tmp_path, list(turns), **kw))
        return worlds[-1]

    yield build
    for w in worlds:
        w.stop()


ASK = ("ask", "Bash", {"command": "slow"})


def ask_board(w):
    r = w.http.post("/board/refresh")
    assert r.status_code == 200, r.text
    return r.json()


def test_a_waiting_turn_marks_its_card_until_it_ends(make):
    """Covers: change-board.12, change-board.13"""
    w = make(h.World, [ASK])
    w.send(change="add-x")
    item = w.waiting()
    assert w.chat.active() == [{"repo": "demo", "change": "add-x", "waiting": True}]
    answer = ask_board(w)
    assert cards(answer)["add-x"]["agent"] == "waiting" and answer["other_turns"] == []
    w.post("answer", id=item["id"], decision="deny")
    w.wait()
    assert w.chat.active() == [] and cards(ask_board(w))["add-x"]["agent"] is None


def test_a_question_marks_its_card_as_waiting(make):
    """Covers: change-board.12"""
    w = make(h.World, [("ask", "AskUserQuestion", {"questions": [{"question": "Which?", "options": [{"label": "A"}]}]})])
    w.send(change="add-x")
    assert w.waiting()["kind"] == "question"
    assert cards(ask_board(w))["add-x"]["agent"] == "waiting"


def test_a_working_turn_marks_its_card_as_running(make):
    """Covers: change-board.11"""
    w = make(h.World)
    release = threading.Event()

    async def working(request, ask):
        while not release.is_set():
            await asyncio.sleep(0.01)
        yield finished("done", "s", None)

    w.agent.run_turn = working
    w.send(change="add-x")
    try:
        assert cards(ask_board(w))["add-x"]["agent"] == "running"
    finally:
        release.set()
    w.wait()


def test_a_turn_without_a_change_is_listed_apart(make):
    """Covers: change-board.14"""
    w = make(h.World, [ASK])
    w.send()
    w.waiting()
    answer = ask_board(w)
    assert answer["other_turns"] == [{"repo": "demo", "change": None, "agent": "waiting"}]
    assert cards(answer)["add-x"]["agent"] is None


def test_a_starting_turn_is_not_shown_on_the_last_ones_change(make):
    w = make(h.World, [h.say("one")], [ASK])
    w.send(change="add-x")
    w.wait()
    seen = []
    w.chat._sign_in = lambda: seen.extend(w.chat.active())  # asked while the second turn starts
    w.send()
    w.waiting()
    assert seen == [{"repo": "demo", "change": None, "waiting": False}]


def test_changes_with_worktrees_have_their_own_marks(make):
    w = make(CloneWorld, [ASK], [ASK])
    for name in ("add-a", "add-b"):
        w.send(change=name)
        w.pending(name)
    found = cards(ask_board(w))
    assert [found[n]["agent"] for n in ("add-a", "add-b", "add-c")] == ["waiting", "waiting", None]


def test_marks():
    found = {"changes": [{"repo": "a", "change": "x", "stage": "ready"}, {"repo": "a", "change": "old", "stage": "archived"}]}
    turns = [{"repo": "a", "change": "x", "waiting": False}, {"repo": "a", "change": "old", "waiting": False}]
    answer = with_turns(found, turns)
    assert [c["agent"] for c in answer["changes"]] == ["running", None]
    assert answer["other_turns"] == [{"repo": "a", "change": "old", "agent": "running"}]  # a turn is never hidden


# --- the route

def test_with_several_checkouts_each_repo_names_its_own(base, tool):
    (base / "co2").mkdir()
    (base / "co2.on").write_text("1")
    stub.make_store(base / "co2", "zinet")
    several = RoadmapTool(tool.binary, store_dir=(base, base / "co2"))
    assert Board(several, stub.openspec(base)).read()["stores"] == {"demo": "stores", "zinet": "co2"}


def test_one_repos_trouble_does_not_hide_the_others(make):
    """Covers: change-board.20"""
    w = make(h.World)
    (w.base / "added.txt").write_text("other")
    stub.make_change(w.base, "add-o", "- [x] one\n- [ ] two\n", why="Other work.", repo="other")
    ask_board(w)
    (w.base / "demo" / "openspec" / "milestones.yaml").write_text(BAD_PLAN)
    answer = ask_board(w)
    assert answer["stages"] == [{"id": "planning", "label": "Planning"}, {"id": "ready", "label": "Ready to apply"},
                                {"id": "in_progress", "label": "In progress"}, {"id": "complete", "label": "Complete"}]
    assert answer["stores"] == {}  # one checkout
    assert [p["repo"] for p in answer["problems"]] == ["demo", "nocode"]  # `nocode` has no OpenSpec folder in this world
    assert "was not found" in answer["problems"][1]["reason"]
    assert cards(answer)["add-x"]["stage"] == "complete"
    assert cards(answer, "other")["add-o"] == {
        "repo": "other", "change": "add-o", "stage": "in_progress", "tasks": {"done": 1, "total": 2}, "summary": "Other work.",
        "archived_on": None, "artifacts": None, "agent": None}


def test_a_missing_store_command_is_an_error(make):
    w = make(h.World)
    w.chat.roadmaps.binary = str(w.base / "absent")
    r = w.http.post("/board/refresh")
    assert r.status_code == 422 and "not found" in r.json()["detail"]
