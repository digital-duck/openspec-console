"""Pi as the agent: `pi --mode rpc` with the Console's permission extension.

Pi asks nothing by itself. `pi_gate.ts` puts every call that is not plainly reading to this runner, which lets edits inside
the code folder and its store run and passes everything else on to `ask`. No prompt is sent unless the extension is loaded.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Optional, Sequence

from ..runner.events import AgentEvent, EventKind
from .base import QUESTION_TOOL, Ask, TurnRequest, error_event, finished, tool_event
from .pi_env import list_models, pi_env

log = logging.getLogger(__name__)
_LINE_LIMIT = 32 * 1024 * 1024
GATE = Path(__file__).with_name("pi_gate.ts")
MARKER = "openspec-console-gate"
MISSING = "Pi is not installed where the engine runs (`pi` is not on its PATH). Install it, or choose another runner."
NO_MODEL = ("Pi has no model it can use. Sign in with `pi auth login`, add one to ~/.pi/agent/models.json, or name a provider "
            "under `pi_key_providers:` in the settings file.")
NO_SESSION = "No session found matching"
_NAMES = {"bash": "Bash", "edit": "Edit", "write": "Write", "read": "Read", "grep": "Grep", "find": "Glob", "ls": "LS"}
_PROTECTED = {".git", ".pi", ".claude"}


def mapped(tool: str, inp: Any) -> tuple[str, dict[str, Any]]:
    """Pi's tool and input under the names the Console knows."""
    inp = dict(inp) if isinstance(inp, dict) else {}
    if tool in ("edit", "write", "read") and "path" in inp:
        inp["file_path"] = inp.pop("path")
    return _NAMES.get(tool, tool), inp


def free_edit(tool: str, inp: dict[str, Any], cwd: Path, add_dirs: Sequence[Path]) -> bool:
    """Whether a file write runs without asking: inside the code folder or the store, and not in a protected place.
    Anything unclear asks."""
    path = inp.get("file_path")
    if tool not in ("Edit", "Write") or not isinstance(path, str) or not path or "~" in path or path.startswith("@") or "\0" in path:
        return False
    real = Path(os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path)))
    if real.parts[-2:] == ("openspec", "decisions.yaml"):
        return False
    for root in (cwd, *add_dirs):
        root = Path(os.path.realpath(root))
        if real.is_relative_to(root):
            return not _PROTECTED.intersection(p.lower() for p in real.relative_to(root).parts)
    return False


def extra_skills(cwd: Path, home: Optional[Path] = None) -> list[Path]:
    """Claude Code skills that Pi would not find by itself."""
    home = home or Path.home()
    own = {p.name for folder in (home / ".agents" / "skills", home / ".pi" / "agent" / "skills") if folder.is_dir()
           for p in folder.iterdir()}
    found: dict[str, Path] = {}
    for folder in (cwd / ".claude" / "skills", home / ".claude" / "skills"):
        if folder.is_dir():
            for skill in sorted(folder.iterdir()):
                if (skill / "SKILL.md").is_file() and skill.name not in own:
                    found.setdefault(skill.name, skill)
    return list(found.values())


def as_skill(prompt: str, commands: set[str]) -> str:
    """`/name ...` as `/skill:name ...` when Pi knows that skill."""
    if prompt.startswith("/"):
        name = prompt[1:].split(maxsplit=1)[0] if prompt[1:].strip() else ""
        if name and f"skill:{name}" in commands:
            return "/skill:" + prompt[1:]
    return prompt


class PiRunner:
    name = "pi"
    agent = "pi"

    def __init__(self, binary: str = "pi", key_providers: Sequence[str] = (), kill_grace: float = 3.0) -> None:
        self.binary, self.key_providers, self.kill_grace = binary, tuple(key_providers), kill_grace
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._stopped = False

    def problem(self, model: Optional[str]) -> Optional[str]:
        """Why no turn can run, or None. A model not listed is let through when its provider is, for Pi to judge."""
        if not shutil.which(self.binary):
            return MISSING
        listed = list_models(self.binary, self.key_providers)
        if not listed:
            return NO_MODEL
        if model and "/" in model and model.split("/")[0] not in {m.split("/")[0] for m in listed}:
            return f"Pi cannot use {model!r} with the keys and sign-ins its turns get. {NO_MODEL}"
        return None

    def version(self) -> Optional[str]:
        try:
            done = subprocess.run([self.binary, "--version"], capture_output=True, text=True, timeout=10, env=pi_env())
        except (OSError, subprocess.SubprocessError):
            return None
        out = (done.stdout or done.stderr).strip()
        return out.splitlines()[0][:80] if done.returncode == 0 and out else None

    def command(self, request: TurnRequest) -> list[str]:
        cmd = [self.binary, "--mode", "rpc", "--no-extensions", "--no-mcp", "--no-approve", "-e", str(GATE),
               "--append-system-prompt", request.system_prompt]
        for skill in extra_skills(request.cwd):
            cmd += ["--skill", str(skill)]
        if request.model:
            cmd += ["--model", request.model]
        if request.effort:
            cmd += ["--thinking", request.effort]
        if request.session_id:
            cmd += ["--session", request.session_id]
        return cmd  # the prompt goes on stdin

    def _send(self, record: dict[str, Any]) -> None:
        proc = self._proc
        if proc is not None and proc.stdin is not None and not proc.stdin.is_closing():
            proc.stdin.write(json.dumps(record).encode() + b"\n")

    async def _records(self, proc):
        """Pi's records, split on LF only (`readline` does just that)."""
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                obj.get("type")
            except (ValueError, AttributeError):
                yield {"type": "unparseable", "raw": line[:2000]}
                continue
            yield obj

    async def _answer(self, request: TurnRequest, ask: Ask, record: dict[str, Any], refused: list[AgentEvent]) -> None:
        """One dialog from the extension. Anything that goes wrong is a denial."""
        reply: dict[str, Any] = {"allow": False, "message": "the user denied this"}
        try:
            body = json.loads(record["placeholder"])
            tool, inp = mapped(body["tool"], body["input"])
            if free_edit(tool, inp, request.cwd, request.add_dirs):
                reply = {"allow": True}
            else:
                got = await ask(tool, inp)
                if got.allow:
                    reply = {"allow": True, "input": got.updated_input or inp}
                else:
                    reply = {"allow": False, "message": got.message or "the user denied this"}
                    if tool != QUESTION_TOOL:
                        refused.append(AgentEvent(EventKind.REFUSED, {"tool": tool, "input": inp}))
        except Exception:
            log.exception("a permission request was not answered")
        self._send({"type": "extension_ui_response", "id": record.get("id"), "value": json.dumps(reply)})

    async def run_turn(self, request: TurnRequest, ask: Ask):
        session, model, provider, version = request.session_id, None, None, None
        usage: dict[str, int] = {}
        waiting: set[asyncio.Task] = set()
        refused: list[AgentEvent] = []
        failure: Optional[str] = None
        sent = False  # a session is reported only once it has the prompt
        proc = stderr = None
        started = time.monotonic()

        def end(status: str) -> AgentEvent:
            return finished(status, session if sent else None, usage or None, int((time.monotonic() - started) * 1000), model,
                            provider=provider, agent_version=version)

        try:
            version = await asyncio.to_thread(self.version)
            try:
                proc = self._proc = await asyncio.create_subprocess_exec(
                    *self.command(request), cwd=str(request.cwd), env=pi_env(self.key_providers), limit=_LINE_LIMIT,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    start_new_session=True)  # its own process group, so Stop also ends what it started
            except (FileNotFoundError, NotADirectoryError, PermissionError) as e:
                yield AgentEvent(EventKind.ERROR, {"reason": f"cannot start {self.binary}: {e}"})
                yield end("error")
                return
            stderr = asyncio.create_task(proc.stderr.read())
            if self._stopped:  # Stop came while it was starting
                await self.cancel()
            self._send({"id": "commands", "type": "get_commands"})
            commands: set[str] = set()
            done = False
            async for record in self._records(proc):
                kind = record.get("type")
                if kind == "response" and record.get("id") == "commands":
                    commands = {c.get("name") for c in (record.get("data") or {}).get("commands") or []}
                    if MARKER not in commands:
                        failure = "Pi did not load the Console's permission check, so nothing was sent to the model."
                        break
                    self._send({"id": "state", "type": "get_state"})
                elif kind == "response" and record.get("id") == "state":
                    session = (record.get("data") or {}).get("sessionId") or session
                    self._send({"id": "prompt", "type": "prompt", "message": as_skill(request.prompt, commands)})
                    sent = True
                elif kind == "response" and not record.get("success", True):
                    failure = str(record.get("error") or "Pi refused the command")
                    break
                elif kind == "response" and record.get("id") == "prompt":
                    if (record.get("data") or {}).get("disposition") == "handled":
                        done = True
                        break
                elif kind == "extension_ui_request":
                    method = record.get("method")
                    if method == "input" and record.get("title") == "openspec-console":
                        task = asyncio.create_task(self._answer(request, ask, record, refused))
                        waiting.add(task)
                        task.add_done_callback(waiting.discard)
                    elif method in ("select", "confirm", "input", "editor"):
                        self._send({"type": "extension_ui_response", "id": record.get("id"), "cancelled": True})
                elif kind == "tool_execution_start":
                    yield tool_event(*mapped(record.get("toolName"), record.get("args")))
                elif kind == "message_end":
                    message = record.get("message") or {}
                    if message.get("role") != "assistant":
                        continue
                    model = message.get("responseModel") or message.get("model") or model
                    provider = message.get("provider") or provider
                    for theirs, ours in (("input", "input_tokens"), ("output", "output_tokens"),
                                         ("cacheRead", "cache_read_input_tokens"), ("cacheWrite", "cache_creation_input_tokens")):
                        count = (message.get("usage") or {}).get(theirs)
                        if count is not None:
                            usage[ours] = usage.get(ours, 0) + count
                    for block in message.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                            yield AgentEvent(EventKind.MESSAGE, {"text": block["text"]})
                    # a later message that goes well means a retry recovered
                    failure = (str(message.get("errorMessage") or "the model reported an error")
                               if message.get("stopReason") == "error" else None)
                elif kind == "auto_retry_end" and not record.get("success"):
                    failure = str(record.get("finalError") or failure or "the model kept failing")
                elif kind == "extension_error":
                    yield AgentEvent(EventKind.ERROR, {"reason": f"the permission check failed: {record.get('error')}"})
                elif kind == "unparseable":
                    yield AgentEvent(EventKind.ERROR, {"reason": "unparseable output", "raw": record["raw"]})
                elif kind == "agent_settled":
                    done = True
                    break
            if not done and failure is None and not self._stopped:
                code = await proc.wait()
                detail = (await stderr).decode("utf-8", errors="replace").strip()[-2000:]
                failure = detail or f"the agent exited with code {code}"
            for event in refused:
                yield event
            if failure and not self._stopped:
                event = error_event(failure)
                if NO_SESSION in failure:
                    event.data["session_missing"] = True
                yield event
            yield end("stopped" if self._stopped else "error" if failure or not done else "done")
        finally:
            for task in list(waiting):
                task.cancel()
            if proc is not None:
                if proc.stdin is not None and not proc.stdin.is_closing():
                    proc.stdin.close()  # asks it to shut down in order
                try:
                    await asyncio.wait_for(proc.wait(), self.kill_grace)
                except asyncio.TimeoutError:
                    self._signal(proc, signal.SIGKILL)
                    await proc.wait()
            if stderr is not None:
                stderr.cancel()
            self._proc = None

    def _signal(self, proc, sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    async def cancel(self) -> None:
        proc = self._proc
        self._stopped = True
        if proc is None or proc.returncode is not None:
            return
        self._send({"type": "abort"})
        self._signal(proc, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), self.kill_grace)
        except asyncio.TimeoutError:
            self._signal(proc, signal.SIGKILL)
