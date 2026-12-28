"""A conversation that moves between agents, what is recorded of its turns, and the migration that made room for it."""
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from sqlmodel import Session, select

import pi_fake
from chat_helpers import World
from openspec_ui import handover
from openspec_ui.agent import pi_env
from openspec_ui.agent.base import FakeAgent, finished
from openspec_ui.agent.pi_runner import PiRunner
from openspec_ui.db.models import ChatTurn
from openspec_ui.runner.events import AgentEvent, EventKind
from test_migrations import alembic_cfg


class Named(FakeAgent):
    """The fake under an agent's name, keeping what it was asked."""

    def __init__(self, agent, provider=None, problem=None):
        super().__init__(name={"claude": "cli"}.get(agent, agent))
        self.agent, self.provider, self.wrong = agent, provider, problem

    async def run_turn(self, request, ask):
        self.calls.append(request)
        yield AgentEvent(EventKind.MESSAGE, {"text": f"{self.agent} answer {len(self.calls)}"})
        yield finished("done", request.session_id or f"{self.agent}-s", model="m1", provider=self.provider, agent_version="9")


class Pi(Named):
    def problem(self, model):
        return self.wrong


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.stop()


def turn(world, agent, message="hello"):
    world.agent = agent
    r = world.send(message)
    assert r.status_code == 202, r.text
    return world.wait()


def warnings(view):
    return [e["data"]["reason"] for e in view["events"] if e["kind"] == "warning" and "was sent" in e["data"]["reason"]]


def test_each_agent_keeps_its_session_and_is_told_what_it_missed(world):
    claude, pi = Named("claude"), Pi("pi", "ollama")
    turn(world, claude, "first")
    view = turn(world, pi, "second")
    assert pi.calls[0].session_id is None
    assert "User: first" in pi.calls[0].prompt and "claude answer 1" in pi.calls[0].prompt
    assert pi.calls[0].prompt.index("User: first") < pi.calls[0].prompt.index("second")
    assert len(warnings(view)) == 1 and warnings(view)[0].startswith("Pi was sent")
    view = turn(world, claude, "/openspec-explore")
    again = claude.calls[1]
    assert again.session_id == "claude-s" and again.prompt.startswith("/openspec-explore")
    assert "User: second" in again.prompt and "User: first" not in again.prompt
    turn(world, claude, "fourth")
    assert "Console record" not in claude.calls[2].prompt and len(warnings(turn(world, pi))) == 3
    assert pi.calls[1].session_id == "pi-s" and "User: fourth" in pi.calls[1].prompt and "User: second" not in pi.calls[1].prompt


def test_a_new_conversation_carries_nothing(world):
    turn(world, Named("claude"), "first")
    assert world.post("new").status_code == 200
    pi = Pi("pi")
    turn(world, pi)
    assert "Console record" not in pi.calls[0].prompt


def test_turns_are_recorded_with_agent_provider_and_model(world):
    turn(world, Named("claude"))
    view = turn(world, Pi("pi", "ollama"))
    turn(world, Named("some-new-agent", "a-new-provider"))
    with Session(world.repo._engine) as s:
        rows = [(t.runner, t.agent, t.agent_version, t.provider, t.model) for t in s.exec(select(ChatTurn).order_by(ChatTurn.created_at))]
    assert rows == [("cli", "claude", "9", "anthropic", "m1"), ("pi", "pi", "9", "ollama", "m1"),
                    ("some-new-agent", "some-new-agent", "9", "a-new-provider", "m1")]
    assert [e for e in view["events"] if e["kind"] == "finished"][-1]["data"]["model"] == "ollama/m1"


def test_pi_does_not_need_the_claude_sign_in_and_says_its_own_problem(tmp_path):
    world = World(tmp_path, sign_in=lambda: "Claude Code is not signed in.")
    try:
        turn(world, Pi("pi"))
        world.agent = Named("claude")
        assert "not signed in" in world.send().json()["detail"]
        world.agent = Pi("pi", problem="Pi has no model it can use.")
        assert "no model" in world.send().json()["detail"]
    finally:
        world.stop()


def test_the_record_keeps_the_newest_within_the_limit():
    events = [("user", {"text": f"message {i}"}) for i in range(10)] + [("tool_call", {"tool": "Bash", "input": {"command": "ls"}}),
                                                                       ("finished", {})]
    text, kept, left = handover.record(events, limit=60)
    assert "(ran: ls)" in text and "message 9" in text and "message 0" not in text and left and kept + left == 11
    assert handover.record([("finished", {})]) == (None, 0, 0)
    assert "..." in handover.record([("user", {"text": "x" * 100})], limit=10)[0]


def test_the_migration_keeps_claudes_sessions_and_labels_old_turns(tmp_path):
    cfg = alembic_cfg(f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(cfg, "0004")
    engine = sa.create_engine(cfg.get_main_option("sqlalchemy.url"))
    chat, now = uuid.uuid4().hex, "2026-12-01 00:00:00"
    with engine.begin() as c:
        c.execute(sa.text("insert into chat_session (id, user_id, workspace_id, repo, agent_session_id, closed, created_at, updated_at) "
                          "values (:i, 'u', 'w', 'demo', 's-old', 0, :n, :n)"), {"i": chat, "n": now})
        c.execute(sa.text("insert into chat_event (id, session_id, user_id, workspace_id, repo, seq, kind, payload, created_at) "
                          "values (:e, :i, 'u', 'w', 'demo', 3, 'user', '{}', :n)"), {"e": uuid.uuid4().hex, "i": chat, "n": now})
        c.execute(sa.text("insert into chat_turn (id, session_id, user_id, workspace_id, repo, phase, runner, status, duration_ms, created_at) "
                          "values (:e, :i, 'u', 'w', 'demo', '', 'cli', 'done', 1, :n)"), {"e": uuid.uuid4().hex, "i": chat, "n": now})
    command.upgrade(cfg, "head")
    with engine.connect() as c:
        assert c.execute(sa.text("select json_extract(agent_sessions, '$.claude.id'), json_extract(agent_sessions, '$.claude.seq') "
                                 "from chat_session")).one() == ("s-old", 3)
        assert c.execute(sa.text("select agent, provider, model from chat_turn")).one() == ("claude", "anthropic", None)
    command.downgrade(cfg, "0004")


def test_a_session_pi_no_longer_has_is_replaced_and_said(world):
    class Forgetful(Pi):
        async def run_turn(self, request, ask):
            if request.session_id:
                self.calls.append(request)
                yield AgentEvent(EventKind.ERROR, {"reason": "No session found matching 'pi-s'", "session_missing": True})
                yield finished("error", request.session_id)
                return
            async for event in super().run_turn(request, ask):
                yield event

    pi = Forgetful("pi")
    turn(world, pi, "first")
    view = turn(world, pi, "second")
    assert [c.session_id for c in pi.calls] == [None, "pi-s", None]
    notes = [e["data"]["reason"] for e in view["events"] if e["kind"] == "warning"]
    assert any(n.startswith("Pi no longer has the session") for n in notes) and not [e for e in view["events"] if e["kind"] == "error"]


def test_what_a_failed_turn_was_sent_is_sent_again(world):
    class Limited(Named):
        async def run_turn(self, request, ask):
            self.calls.append(request)
            yield AgentEvent(EventKind.ERROR, {"reason": "usage limit reached"})
            yield finished("error", request.session_id)

    turn(world, Named("claude"), "first")
    turn(world, Pi("pi"), "second")
    limited, claude = Limited("claude"), Named("claude")
    turn(world, limited, "third")
    turn(world, claude, "fourth")
    assert "User: second" in limited.calls[0].prompt and "User: second" in claude.calls[0].prompt
    assert claude.calls[0].session_id == "claude-s"


def test_pi_through_the_console_asks_about_destructive_calls_and_records_its_questions(world, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pi_env._LISTED.clear()
    pi_fake.write_script(tmp_path, [{"tool": "bash", "input": {"command": "make"}}, {"tool": "bash", "input": {"command": "rm a.py"}},
                                    {"tool": "AskUserQuestion", "input": {"questions": [{"question": "Which?", "options": []}]}}])
    world.agent = PiRunner(pi_fake.pi_command(tmp_path))
    assert world.post("accept-all", on=True).status_code == 200
    assert world.send().status_code == 202
    item = world.waiting()
    assert item["tool"] == "Bash" and item["destructive"] == "rm"
    assert world.post("answer", id=item["id"], decision="deny").status_code == 200
    view = world.wait(lambda v: any(p["kind"] == "question" for p in v["pending"]))
    assert view["decisions"]["pending"] == 1
    assert world.post("answer", id=view["pending"][0]["id"], answers={"Which?": "a"}).status_code == 200  # a question, though Accept All is on
    world.wait()
    assert [r[0] for r in pi_fake.ran(tmp_path)] == ["bash", "AskUserQuestion"]


def test_pi_not_ready_is_refused_though_claude_is_signed_in(world):
    world.agent = Pi("pi", problem="Pi has no model it can use.")
    assert "no model" in world.send().json()["detail"]
