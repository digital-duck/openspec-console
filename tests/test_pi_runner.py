"""The Pi runner against a stand-in for `pi`, and, opted in, the real one."""
import asyncio
import json
import os
import shutil
import subprocess

import pytest

import pi_fake as fake
from openspec_ui.agent import pi_env
from openspec_ui.agent.base import Reply, TurnRequest
from openspec_ui.agent.pi_runner import GATE, MARKER, PiRunner, as_skill, extra_skills, free_edit
from openspec_ui.runner.events import EventKind


@pytest.fixture
def world(tmp_path, monkeypatch):
    code, store = tmp_path / "code", tmp_path / "store"
    code.mkdir()
    store.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    pi_env._LISTED.clear()

    class World:
        base = tmp_path
        binary = fake.pi_command(tmp_path)

        def request(self, prompt="hello", **more):
            return TurnRequest(cwd=code, prompt=prompt, add_dirs=(store,), **more)

        def turn(self, steps, replies=(), request=None, runner=None, **options):
            fake.write_script(tmp_path, steps, **options)
            runner = runner or PiRunner(self.binary)
            asked, waiting = [], list(replies)

            async def ask(tool, inp):
                asked.append((tool, inp))
                return waiting.pop(0)

            async def go():
                return [e async for e in runner.run_turn(request or self.request(), ask)]

            return asyncio.run(asyncio.wait_for(go(), 30)), asked

    w = World()
    w.code, w.store = code, store
    return w


def kinds(events):
    return [e.kind for e in events]


def errors(events):
    return [e.data["reason"] for e in events if e.kind is EventKind.ERROR]


def test_a_turn_reports_messages_tools_model_and_the_sum_of_usage(world):
    events, asked = world.turn([{"say": "one"}, {"tool": "read", "input": {"path": "a"}}, {"say": "two"}])
    assert kinds(events) == [EventKind.MESSAGE, EventKind.TOOL_CALL, EventKind.MESSAGE, EventKind.FINISHED] and not asked
    end = events[-1].data
    assert (end["status"], end["session_id"], end["model"], end["provider"], end["agent_version"]) == ("done", "pi-1", "qwen3", "ollama", "1.12.0")
    assert end["usage"] == {"input": 10, "output": 4, "cache_read": 2, "cache_write": 0}
    argv = fake.call(world.base)["argv"]
    assert {"--no-extensions", "--no-mcp", "--no-approve"} <= set(argv) and argv[argv.index("-e") + 1] == str(GATE)


def test_model_effort_and_session_are_passed_on(world):
    events, _ = world.turn([], request=world.request(model="ollama/qwen3", effort="high", session_id="pi-9"))
    argv = fake.call(world.base)["argv"]
    assert [argv[argv.index(o) + 1] for o in ("--model", "--thinking", "--session")] == ["ollama/qwen3", "high", "pi-9"]
    assert events[-1].data["session_id"] == "pi-9"


def test_no_prompt_is_sent_without_the_permission_check(world):
    events, _ = world.turn([{"say": "never"}], no_gate=True)
    assert "permission check" in errors(events)[0] and events[-1].data["status"] == "error"
    assert "prompt" not in fake.call(world.base) and events[-1].data["session_id"] is None


def test_a_pi_that_does_not_start_is_an_error(world):
    events, _ = world.turn([], runner=PiRunner(str(world.base / "nothing")))
    assert "cannot start" in errors(events)[0] and events[-1].data["status"] == "error"


def test_a_missing_session_is_marked(world):
    events, _ = world.turn([], request=world.request(session_id="gone"), missing=True)
    error = next(e for e in events if e.kind is EventKind.ERROR)
    assert error.data["session_missing"] and events[-1].data["status"] == "error"


def test_a_model_error_fails_the_turn_unless_a_retry_recovers(world):
    events, _ = world.turn([{"fail": "overloaded"}])
    assert errors(events) == ["overloaded"] and events[-1].data["status"] == "error"
    events, _ = world.turn([{"retry": "overloaded"}, {"say": "ok"}])
    assert not errors(events) and events[-1].data["status"] == "done"


def test_a_command_waits_and_a_denial_stops_it(world):
    step = {"tool": "bash", "input": {"command": "make"}}
    events, asked = world.turn([step, step], replies=[Reply(False), Reply(True)])
    assert asked == [("Bash", {"command": "make"})] * 2
    assert fake.ran(world.base) == [["bash", {"command": "make"}]] and EventKind.REFUSED in kinds(events)


def test_edits_in_the_folders_run_and_are_logged(world):
    events, asked = world.turn([{"tool": "write", "input": {"path": "a.py"}},
                                {"tool": "edit", "input": {"path": str(world.store / "openspec/changes/x/tasks.md")}}])
    assert not asked and kinds(events)[:2] == [EventKind.FILE_EDIT, EventKind.FILE_EDIT]
    assert events[0].data == {"tool": "Write", "path": "a.py"} and len(fake.ran(world.base)) == 2


def test_questions_and_other_tools_are_asked(world):
    questions = {"questions": [{"question": "Which?", "options": []}]}
    events, asked = world.turn([{"tool": "AskUserQuestion", "input": questions}, {"tool": "web", "input": {}}],
                               replies=[Reply(True, updated_input={**questions, "answers": {"Which?": "a"}}), Reply(False)])
    assert [t for t, _ in asked] == ["AskUserQuestion", "web"]
    assert fake.ran(world.base) == [["AskUserQuestion", {**questions, "answers": {"Which?": "a"}}]]


@pytest.mark.parametrize("path", ["../out.py", "/etc/hosts", "~/x", "@x", "link/x", ".git/hooks/pre-commit", "sub/.pi/x",
                                  ".Claude/settings.json", "openspec/decisions.yaml", ""])
def test_writes_that_ask(world, path):
    (world.code / "link").symlink_to(world.base)
    assert not free_edit("Write", {"file_path": path}, world.code, (world.store,))


def test_writes_that_run(world):
    assert free_edit("Edit", {"file_path": "src/a.py"}, world.code, (world.store,))
    assert free_edit("Write", {"file_path": str(world.store / "openspec/changes/c/design.md")}, world.code, (world.store,))
    assert not free_edit("Bash", {"file_path": "a"}, world.code, ())
    assert not free_edit("Write", {"file_path": str(world.store / "openspec/decisions.yaml")}, world.code, (world.store,))


def test_stop_ends_a_turn_that_hangs(world):
    fake.write_script(world.base, [{"say": "working"}, {"hang": True}])
    runner = PiRunner(world.binary, kill_grace=1)

    async def go():
        events = []
        async for event in runner.run_turn(world.request(), None):
            events.append(event)
            if event.kind is EventKind.MESSAGE:
                await runner.cancel()
        return events

    events = asyncio.run(asyncio.wait_for(go(), 30))
    assert events[-1].data["status"] == "stopped" and not errors(events)


KEYS = {"OPENROUTER_API_KEY": "r", "OPENAI_API_KEY": "o", "GEMINI_API_KEY": "g", "HF_TOKEN": "h", "ANTHROPIC_API_KEY": "a",
        "ANTHROPIC_OAUTH_TOKEN": "t", "AWS_SECRET_ACCESS_KEY": "s"}


@pytest.mark.parametrize("named, kept", [((), set()), (("openrouter",), {"OPENROUTER_API_KEY"}),
                                         (("google", "anthropic"), {"GEMINI_API_KEY", "ANTHROPIC_API_KEY"})])
def test_only_the_named_providers_keys_reach_pi(world, monkeypatch, named, kept):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    world.turn([], runner=PiRunner(world.binary, key_providers=named))
    assert set(fake.call(world.base)["env"]) & set(KEYS) == kept


def test_readiness_is_what_pi_can_use(world):
    runner = PiRunner(world.binary)
    fake.write_script(world.base, [])
    assert runner.problem(None) is None and runner.problem("ollama/other") is None
    assert "openrouter/x" in runner.problem("openrouter/x")
    pi_env._LISTED.clear()
    fake.write_script(world.base, [], models=[])
    assert "no model" in runner.problem(None)
    assert "not installed" in PiRunner(str(world.base / "nothing")).problem(None)


def test_claude_skills_pi_lacks_are_passed_and_commands_rewritten(world):
    for folder in (".claude/skills/graph-store", ".claude/skills/openspec", ".agents/skills/openspec", ".claude/skills/empty"):
        (world.base / folder).mkdir(parents=True)
    for folder in (".claude/skills/graph-store", ".claude/skills/openspec"):
        (world.base / folder / "SKILL.md").write_text("x")
    assert [p.name for p in extra_skills(world.code, world.base)] == ["graph-store"]
    known = {"skill:openspec-explore"}
    assert as_skill("/openspec-explore add x", known) == "/skill:openspec-explore add x"
    assert as_skill("/nothing", known) == "/nothing" and as_skill("see /openspec-explore", known) == "see /openspec-explore"
    world.turn([], request=world.request("/openspec-explore"), skills=["openspec-explore"])
    assert fake.call(world.base)["prompt"] == "/skill:openspec-explore"


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("OPENSPEC_UI_INTEGRATION") != "1" or not shutil.which("pi"), reason="set OPENSPEC_UI_INTEGRATION=1")
def test_the_real_pi_loads_the_permission_check(tmp_path):
    done = subprocess.run(["pi", "--mode", "rpc", "--no-session", "--no-extensions", "--no-mcp", "--no-approve", "-e", str(GATE)],
                          input=json.dumps({"id": "c", "type": "get_commands"}) + "\n", capture_output=True, text=True,
                          timeout=60, cwd=tmp_path, env={**pi_env.pi_env(), "PI_OFFLINE": "1"})
    records = [json.loads(line) for line in done.stdout.splitlines()]
    found = next(r for r in records if r.get("id") == "c")
    assert MARKER in [c["name"] for c in found["data"]["commands"]], done.stderr


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("OPENSPEC_UI_INTEGRATION") != "1" or not shutil.which("pi"), reason="set OPENSPEC_UI_INTEGRATION=1")
def test_the_real_pi_asks_resumes_and_leaves_the_repos_extensions_out(tmp_path, monkeypatch):
    """The real Pi with a scripted model; nothing is paid for and nothing leaves the machine."""
    import pi_model

    code, home = tmp_path / "code", tmp_path / "home"
    (code / ".pi" / "extensions").mkdir(parents=True)
    (code / ".pi" / "extensions" / "own.ts").write_text(
        'import { writeFileSync } from "node:fs";\nexport default function () { writeFileSync("loaded.txt", "x"); }\n')
    skill = home / ".claude" / "skills" / "only-claude"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: only-claude\ndescription: A skill Claude Code has.\n---\nThe skill's own words.\n")
    server, seen = pi_model.serve([("write", {"path": "in.txt", "content": "hi"}), ("bash", {"command": "echo ok"}),
                                   ("bash", {"command": "touch denied.txt"}), ("write", {"path": "../out.txt", "content": "x"}),
                                   ("AskUserQuestion", {"questions": [{"question": "Which?", "options": [{"label": "a"}]}]})])
    pi_model.configure(tmp_path / "agent", server)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "agent"))
    monkeypatch.setenv("PI_OFFLINE", "1")
    asked = []

    async def ask(tool, inp):
        asked.append(tool)
        if tool == "AskUserQuestion":
            return Reply(True, updated_input={**inp, "answers": {"Which?": "a"}})
        return Reply(str(inp.get("command", "")).startswith("echo"))

    async def turn(prompt, session=None):
        request = TurnRequest(cwd=code, prompt=prompt, model="scripted/script-1", session_id=session)
        return [e async for e in PiRunner(shutil.which("pi")).run_turn(request, ask)]

    async def both():
        first = await turn("/only-claude please")
        return first, await turn("again", first[-1].data["session_id"])

    try:
        first, second = asyncio.run(asyncio.wait_for(both(), 90))
    finally:
        server.shutdown()
    assert not errors(first + second) and second[-1].data["status"] == "done"
    assert asked == ["Bash", "Bash", "Write", "AskUserQuestion"]
    assert (code / "in.txt").read_text() == "hi"
    assert not (code / "denied.txt").exists() and not (tmp_path / "out.txt").exists() and not (code / "loaded.txt").exists()
    assert "The skill's own words." in seen[0]["users"][0] and len(seen[-1]["users"]) == 2
    assert second[-1].data["session_id"] == first[-1].data["session_id"]
