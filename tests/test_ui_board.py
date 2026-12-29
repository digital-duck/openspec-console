"""The board page over the real engine API, with the store command and `openspec` stubbed."""
import os
from urllib.parse import parse_qs

import httpx
import pytest

import chat_helpers as h
import roadmap_stub as stub
from helpers import open_page
from openspec_ui.ui.client import ApiClient

ASK = ("ask", "Bash", {"command": "slow"})


@pytest.fixture
def make(tmp_path, monkeypatch):
    worlds = []

    def build(*turns):
        w = h.World(tmp_path, turns)
        worlds.append(w)
        stub.openspec(w.base)
        monkeypatch.setenv("PATH", f"{w.base}{os.pathsep}{os.environ['PATH']}")
        (w.base / "nocode" / "openspec").mkdir(parents=True)
        (w.base / "added.txt").write_text("other")
        stub.make_change(w.base, "new-idea")
        stub.make_change(w.base, "ready-one", "- [ ] a\n- [ ] b\n", why="Greets <b>people</b> **well**.")
        stub.make_change(w.base, "going", "- [x] a\n- [ ] b\n", why="Moves on.", repo="other")
        w.client = ApiClient("http://engine.test", http=w.http)
        return w

    yield build
    for w in worlds:
        w.stop()


def board(w, **kw):
    return open_page(w.client, None, **kw)


def names(at, stage=None) -> list[str]:
    """The names on the cards, in the order shown."""
    return [parse_qs(p.query_string)["item"][0] for p in cards(at) if stage is None or stage in columns(at)[parse_qs(p.query_string)["item"][0]]]


def cards(at) -> list:
    return [e.proto for e in at.main.get("page_link")]


def columns(at) -> dict[str, str]:
    """{change: the heading of its column}"""
    return {parse_qs(e.proto.query_string)["item"][0]: column.markdown[0].value for column in at.main.columns
            if column.markdown for e in column.get("page_link")}


def headings(at) -> list[str]:
    return [c.markdown[0].value.split("] ")[-1] for c in at.main.columns if c.markdown]


def html(at) -> str:
    return " ".join(e.proto.body for e in at.main.get("html"))


def texts(at) -> str:
    return " | ".join(str(e.value) for kind in ("info", "warning", "error", "caption") for e in getattr(at.main, kind))


# --- the menu and addresses

def test_the_board_opens_first(make):
    """Covers: change-board.32"""
    at = board(make())
    assert set(names(at)) == {"new-idea", "ready-one", "going", "add-x"} and "roadmap_repo" not in [s.key for s in at.selectbox]


def test_the_menu_is_one_flat_list(make, monkeypatch):
    import streamlit as st

    seen, real = [], st.navigation
    monkeypatch.setattr(st, "navigation", lambda pages, **kw: seen.append(pages) or real(pages, **kw))
    board(make())
    assert [p.title for p in seen[-1]] == ["OpenSpec", "Console", "Chat Log", "Settings"]


def test_an_old_console_bookmark_opens_the_console(make):
    """Covers: change-board.33"""
    w = make()
    w.client.refresh_roadmap("demo")
    at = board(w, store="stores", repo="demo", view="changes", item="ready-one")
    assert at.selectbox(key="roadmap_repo").value == "demo" and "ready-one" in [s.value for s in at.main.subheader]
    assert {k: at.query_params[k] for k in ("repo", "view", "item")} == {"repo": "demo", "view": "changes", "item": "ready-one"}


def test_a_card_opens_its_change_when_the_console_showed_another_repo(make):
    """Covers: change-board.18, change-board.31"""
    w = make()
    at = open_page(w.client, repo="demo", view="milestones")
    at.switch_page("board_page.py")
    at.query_params.clear()
    at.run()
    card = next(p for p in cards(at) if "going" in p.query_string)
    assert parse_qs(card.query_string) == {"repo": ["other"], "view": ["changes"], "item": ["going"]}
    at.switch_page("console_page.py")
    at.query_params.update(parse_qs(card.query_string))
    at.run()
    assert not at.exception and at.selectbox(key="roadmap_repo").value == "other"
    assert "going" in [s.value for s in at.main.subheader]
    assert any("tasks (1/2)" in t.value for t in at.main.text)  # the count its card showed


def test_the_menu_goes_back_to_the_board_from_a_repo(make):
    """Covers: change-board.34"""
    w = make()
    at = open_page(w.client, repo="demo", view="changes", item="ready-one")
    at.switch_page("board_page.py")
    at.query_params.clear()  # as picking OpenSpec in the menu does
    at.run()
    assert set(names(at)) == {"new-idea", "ready-one", "going", "add-x"} and "roadmap_repo" not in [s.key for s in at.selectbox]


# --- cards

def test_each_stage_has_its_column_and_count(make):
    """Covers: change-board.1, change-board.2, change-board.3, change-board.4"""
    at = board(make())
    assert headings(at) == ["**Planning** (1)", "**Ready to apply** (1)", "**In progress** (1)", "**Complete** (1)"]
    where = columns(at)
    assert "Planning" in where["new-idea"] and "Ready" in where["ready-one"] and "In progress" in where["going"] and "Complete" in where["add-x"]


def test_a_card_shows_repo_summary_and_progress_or_artifacts(make):
    """Covers: change-board.6, change-board.9"""
    found = html(board(make()))
    assert "Moves on." in found and "1/2 tasks" in found and "0/2 tasks" in found and "1/1 tasks" in found and ">other<" in found
    assert "\u2192 Proposal next" in found and "\u2026 Specs" in found


def test_text_of_a_proposal_is_never_markup(make):
    """Covers: change-board.8"""
    found = html(board(make()))
    assert "Greets &lt;b&gt;people&lt;/b&gt; well." in found and "<b>" not in found


def test_a_card_says_that_the_agent_waits_or_runs(make, monkeypatch):
    """Covers: change-board.11, change-board.12, change-board.13"""
    w = make([ASK])
    w.send(change="ready-one")
    item = w.waiting()
    at = board(w)
    assert "waits for your answer" in html(at) and "agent running" not in html(at)
    with monkeypatch.context() as m:
        m.setattr(w.chat, "active", lambda: [{"repo": "demo", "change": "ready-one", "waiting": False}])
        assert "agent running" in html(at.run())
    w.post("answer", id=item["id"], decision="deny")
    w.wait()
    assert "board-agent" not in html(at.run()).split("</style>")[-1]


def test_a_turn_without_a_change_is_a_line_above_the_columns(make):
    """Covers: change-board.14"""
    w = make([ASK])
    w.send()
    w.waiting()
    first = cards(board(w))[0]
    assert "no change selected: waits for your answer" in first.label and parse_qs(first.query_string)["repo"] == ["demo"]


# --- trouble

def test_a_repo_in_trouble_is_named_and_the_rest_is_shown(make):
    """Covers: change-board.20"""
    w = make()
    board(w)
    (w.base / "demo" / "openspec" / "milestones.yaml").write_text("milestones: [{id: a}, {id: a}]\n")
    at = board(w)
    assert "**demo**" in texts(at) and "repeated milestone id" in texts(at) and {"going", "add-x"} <= set(names(at))


def answering(handler) -> ApiClient:
    return ApiClient("http://engine.test", http=httpx.Client(base_url="http://engine.test", transport=httpx.MockTransport(handler)))


def test_an_unreachable_engine_is_an_error_not_a_crash():
    """Covers: change-board.22"""
    def refuse(request):
        raise httpx.ConnectError("refused")

    assert "Engine unreachable" in texts(open_page(answering(refuse), None))


def test_an_older_engine_says_to_restart():
    at = open_page(answering(lambda request: httpx.Response(404, json={"detail": "Not Found"})), None)
    assert "Restart `openspec-console serve`" in texts(at)


# --- narrowing and ordering

def test_a_card_link_is_the_address_the_console_keeps(make, monkeypatch):
    """Otherwise the browser's Back cannot leave the Console."""
    w = make()
    real = w.client.board
    monkeypatch.setattr(w.client, "board", lambda: {**real(), "stores": {"demo": "stores", "other": "co2"}})
    links = {parse_qs(c.query_string)["item"][0]: parse_qs(c.query_string) for c in cards(board(w))}
    assert links["going"] == {"store": ["co2"], "repo": ["other"], "view": ["changes"], "item": ["going"]}


def test_picking_a_repo(make):
    """Covers: change-board.27"""
    at = board(make())
    pills = at.main.get("button_group")[0]
    assert [o.content for o in pills.proto.options] == ["All (4)", ":blue[\u25CF] demo (3)", ":orange[\u25CF] other (1)"]
    pick(at, "other")
    assert names(at) == ["going"] and headings(at) == ["**Planning** (0)", "**Ready to apply** (0)", "**In progress** (1)", "**Complete** (0)"]


def two_stores(w, monkeypatch, names=("openspec-store", "graph-store")):
    real = w.client.board
    monkeypatch.setattr(w.client, "board", lambda: {**real(), "stores": {"demo": names[0], "other": names[1]}})


def test_the_store_choice_opens_on_openspec_store(make, monkeypatch):
    """Covers: change-board.23"""
    w = make()
    two_stores(w, monkeypatch)
    at = board(w)
    box = at.selectbox(key="board_store")
    assert box.options == ["openspec-store", "graph-store", "All"] and box.value == "openspec-store"
    assert set(names(at)) == {"new-idea", "ready-one", "add-x"}  # demo's cards only
    assert [o.content for o in at.main.get("button_group")[0].proto.options] == ["All (3)", ":blue[\u25CF] demo (3)"]


def test_picking_another_store_or_all(make, monkeypatch):
    """Covers: change-board.24"""
    w = make()
    two_stores(w, monkeypatch)
    at = board(w)
    at.selectbox(key="board_store").set_value("graph-store").run()
    assert names(at) == ["going"]
    at.selectbox(key="board_store").set_value("All").run()
    assert set(names(at)) == {"new-idea", "ready-one", "add-x", "going"}
    assert [o.content for o in at.main.get("button_group")[0].proto.options][0] == "All (4)"


def test_without_openspec_store_the_choice_opens_on_all(make, monkeypatch):
    """Covers: change-board.23"""
    w = make()
    two_stores(w, monkeypatch, ("co1", "co2"))
    at = board(w)
    assert at.selectbox(key="board_store").value == "All" and at.selectbox(key="board_store").options == ["co1", "co2", "All"]


def test_one_store_has_no_store_choice(make):
    """Covers: change-board.25"""
    assert "board_store" not in [e.key for e in board(make()).selectbox]


def pick(at, repo):
    at.session_state["board_repo"] = repo
    at.run()
    assert not at.exception, at.exception


@pytest.mark.parametrize("q, expected", [("READY", {"ready-one"}), ("Moves", {"going"}), ("other", {"going"}), ("  ", {"new-idea", "ready-one", "going", "add-x"})])
def test_search_covers_name_repo_and_summary(make, q, expected):
    """Covers: change-board.28"""
    at = board(make())
    at.text_input(key="board_q").input(q).run()
    assert set(names(at)) == expected


def test_nothing_matches(make):
    """Covers: change-board.29"""
    at = board(make())
    at.text_input(key="board_q").input("nowhere").run()
    assert "No change matches." in texts(at) and not names(at) and not headings(at)


def test_sorting(make):
    w = make()
    stub.make_change(w.base, "a-half", "- [x] a\n- [ ] b\n")
    stub.make_change(w.base, "b-most", "- [x] a\n- [x] b\n- [ ] c\n")
    at = board(w)
    order = {}
    for sort in at.selectbox(key="board_sort").options:
        at.selectbox(key="board_sort").set_value(sort).run()
        order[sort] = names(at, "In progress")
    assert order == {"Name A-Z": ["a-half", "b-most", "going"], "Name Z-A": ["going", "b-most", "a-half"],
                     "Most done first": ["b-most", "a-half", "going"], "Least done first": ["a-half", "going", "b-most"]}


def test_archived_changes_are_listed_on_request_newest_first(make):
    """Covers: change-board.30"""
    w = make()
    for day in range(1, 29):
        stub.make_change(w.base, f"archive/2026-01-{day:02}-old-{day}")
    for day in range(1, 6):
        stub.make_change(w.base, f"archive/2026-02-{day:02}-late-{day}")
    at = board(w)
    assert not any(n.startswith(("old", "late")) for n in names(at))
    at.toggle(key="board_archived").set_value(True).run()
    shown = names(at, "Archived")
    assert len(shown) == 30 and shown[:6] == ["late-5", "late-4", "late-3", "late-2", "late-1", "old-28"]
    assert headings(at)[-1] == "**Archived** (33)" and "30 of 33 are shown" in texts(at) and "Archived 2026-02-05" in html(at)


def test_a_check_shows_new_progress_and_keeps_the_choices(make):
    """Covers: change-board.19"""
    w = make()
    at = board(w)
    pick(at, "demo")
    at.selectbox(key="board_sort").set_value("Name Z-A").run()
    at.text_input(key="board_q").input("one").run()
    stub.make_change(w.base, "ready-one", "- [x] a\n- [ ] b\n")  # ticked meanwhile, and a new change elsewhere
    stub.make_change(w.base, "extra", "- [ ] a\n", repo="other")
    at.run()
    assert names(at) == ["ready-one"] and "In progress" in columns(at)["ready-one"]
    assert (at.session_state["board_repo"], at.selectbox(key="board_sort").value, at.text_input(key="board_q").value) == ("demo", "Name Z-A", "one")


def test_the_board_checks_by_itself_often_enough(make, monkeypatch):
    """Covers: change-board.19"""
    import streamlit as st

    every, real = [], st.fragment
    monkeypatch.setattr(st, "fragment", lambda f=None, *, run_every=None: every.append(run_every) or real(f, run_every=run_every))
    board(make())
    assert 0 < every[-1] <= 15


def test_the_choices_survive_a_visit_to_the_console(make):
    at = board(make())
    pick(at, "demo")
    at.text_input(key="board_q").input("one").run()
    at.switch_page("console_page.py").run()
    at.switch_page("board_page.py")
    at.query_params.clear()
    at.run()
    assert names(at) == ["ready-one"] and at.text_input(key="board_q").value == "one"


def test_clear_empties_the_search_and_puts_store_and_sort_back(make, monkeypatch):
    """Covers: change-board.26"""
    w = make()
    two_stores(w, monkeypatch)
    at = board(w)
    at.selectbox(key="board_store").set_value("All").run()
    at.selectbox(key="board_sort").set_value("Name Z-A").run()
    at.text_input(key="board_q").set_value("going").run()
    pick(at, "demo")
    at.toggle(key="board_archived").set_value(True).run()
    at.button(key="board_clear").click().run()
    assert not at.exception, at.exception
    assert at.text_input(key="board_q").value == "" and at.selectbox(key="board_sort").value == "Name A-Z"
    assert at.selectbox(key="board_store").value == "openspec-store"
    assert at.session_state["board_repo"] == "demo"  # the repo pill is not part of Clear
    assert at.toggle(key="board_archived").value is True  # nor is the Archived switch


def test_the_controls_are_in_the_sidebar_in_order(make, monkeypatch):
    w = make()
    two_stores(w, monkeypatch)
    at = board(w)
    keys = [e.key for e in at.sidebar if getattr(e, "key", None) and e.key.startswith("board_")]
    assert keys == ["board_store", "board_sort", "board_q", "board_archived", "board_clear"]
    assert not [e for e in at.main.get("selectbox")] and not at.main.get("text_input") and not at.main.get("toggle")
    assert at.main.get("button_group")  # the repo pills stay on the page
