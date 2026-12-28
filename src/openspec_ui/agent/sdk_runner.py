"""The optional runner: the Claude Agent SDK (`pip install 'openspec-console[sdk]'`, OPENSPEC_UI_RUNNER=sdk)."""

from __future__ import annotations

import os
import shutil
from typing import Any, Optional

from ..runner.events import AgentEvent, EventKind
from .base import API_KEY_VARS, Ask, RunnerUnavailable, TurnRequest, error_event, finished, refused_events, reported_model, tool_event

MISSING = ("The Agent SDK is not installed. Run `pip install 'openspec-console[sdk]'` where the engine runs, "
           "or set OPENSPEC_UI_RUNNER=cli.")


def load_sdk():
    try:
        import claude_agent_sdk
    except ImportError:
        raise RunnerUnavailable(MISSING) from None
    return claude_agent_sdk


class SdkRunner:
    name = "sdk"
    agent = "claude"

    def __init__(self, binary: str = "claude") -> None:
        self.binary = binary
        self._sdk = load_sdk()
        self._client = None
        self._stopped = False

    def _options(self, request: TurnRequest, ask: Ask):
        sdk = self._sdk

        async def can_use_tool(name: str, inp: dict[str, Any], _context):
            reply = await ask(name, inp)
            if reply.allow:
                return sdk.PermissionResultAllow(updated_input=reply.updated_input or inp)
            return sdk.PermissionResultDeny(message=reply.message or "the user denied this")

        chosen = {k: v for k, v in (("model", request.model), ("effort", request.effort)) if v}  # only what is set
        return sdk.ClaudeAgentOptions(
            **chosen, cwd=str(request.cwd), add_dirs=[str(d) for d in request.add_dirs], resume=request.session_id,
            cli_path=shutil.which(self.binary), can_use_tool=can_use_tool,
            # as in the terminal: the user's and the repo's settings, skills and CLAUDE.md
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code", "append": request.system_prompt})

    async def run_turn(self, request: TurnRequest, ask: Ask):
        sdk = self._sdk
        for name in API_KEY_VARS:  # the SDK passes the engine's own environment on, so they are removed from it
            os.environ.pop(name, None)
        session, done, model, version = request.session_id, False, None, None
        try:
            async with sdk.ClaudeSDKClient(options=self._options(request, ask)) as client:
                self._client = client
                if not self._stopped:
                    await client.query(request.prompt)
                    async for message in client.receive_response():
                        data = getattr(message, "data", None)  # a system message carries the version
                        version = (data.get("claude_code_version") if isinstance(data, dict) else None) or version
                        if isinstance(message, sdk.AssistantMessage):
                            model = reported_model(getattr(message, "model", None)) or model
                            for block in message.content:
                                if isinstance(block, sdk.TextBlock) and block.text:
                                    yield AgentEvent(EventKind.MESSAGE, {"text": block.text})
                                elif isinstance(block, sdk.ToolUseBlock):
                                    yield tool_event(block.name, block.input or {})
                        elif isinstance(message, sdk.ResultMessage):
                            done, session = True, message.session_id or session
                            failed = message.is_error or message.subtype not in (None, "success")
                            for ev in refused_events(message.permission_denials):
                                yield ev
                            if failed and not self._stopped:
                                reason = message.result or "; ".join(getattr(message, "errors", None) or []) or message.subtype
                                yield error_event(str(reason))
                            status = "stopped" if self._stopped else "error" if failed else "done"
                            yield finished(status, session, message.usage, message.duration_ms, model, agent_version=version)
        except Exception as e:  # the SDK raises its own errors for a missing CLI or a dead process
            if not self._stopped:
                yield error_event(f"{type(e).__name__}: {e}")
        finally:
            self._client = None
        if not done:
            yield finished("stopped" if self._stopped else "error", session, model=model)

    async def cancel(self) -> None:
        self._stopped = True
        if self._client is not None:
            try:
                await self._client.interrupt()
            except Exception:  # already gone
                pass
