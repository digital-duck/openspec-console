"""HTTP API over the engine. Thin: no business rules live here (UIs are replaceable)."""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .agent.base import RunnerUnavailable
from .app_settings import KEYS, SettingsError, agents
from .board import Board, with_turns
from .chat import ChatBusy, ChatError, ChatService
from .chatlog import ChatLog, LogError
from .config import Settings
from .decisions import DecisionError
from .roadmap import RoadmapError, RoadmapTool
from .setup import SetupBusy, SetupError, SetupService


# The engine is for this machine only: the names a request may address it by, and pages that may call it.
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class SpecIn(BaseModel):
    """The spec selected in the Specs view, as the page shows it: what the agent is told with a message."""
    name: str
    state: str = "published"
    changes: list[str] = []
    modified_by: list[str] = []


class SendIn(BaseModel):
    repo: str
    message: str
    change: Optional[str] = None
    spec: Optional[SpecIn] = None


class ActionIn(BaseModel):
    repo: str
    action: str
    change: Optional[str] = None
    name: Optional[str] = None  # the change an exploration is saved into


class BatchIn(BaseModel):
    repo: str
    changes: list[str]
    change: Optional[str] = None  # the selected one: its conversation says whether Accept All is on
    action: str = "apply"  # apply | archive: what to do with the ticked changes of the matching state


class AcceptAllIn(BaseModel):
    repo: str
    on: bool
    change: Optional[str] = None


class ConversationIn(BaseModel):
    """A repo's conversation, or that of a change where changes have their own."""

    repo: str
    change: Optional[str] = None


class RemoveWorktreeIn(BaseModel):
    repo: str
    change: str
    seen: list[str]  # the files the user was told would be lost


class ReplyIn(BaseModel):
    repo: str
    id: str
    decision: Optional[str] = None
    answers: Optional[dict[str, str]] = None


class DecideIn(BaseModel):
    repo: str
    id: str
    answers: Optional[dict[str, str]] = None


class ApproveIn(BaseModel):
    """One document; there is no approval of several."""

    repo: str
    change: str
    document: str
    fingerprint: str  # of the text the user saw


class RequestChangeIn(BaseModel):
    repo: str
    change: str
    document: str
    comment: str


class RepoIn(BaseModel):
    repo: str


class SnapshotIn(BaseModel):
    repo: str
    name: str


class EvidenceIn(BaseModel):
    repo: str
    change: str


class SettingsIn(BaseModel):
    """Only the settings sent are changed; null puts one back to its default."""

    runner: Optional[str] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    max_turns: Optional[int] = None
    pi_model: Optional[str] = None
    test_evidence: Optional[list[str]] = None


class StoreIn(BaseModel):
    """A new store by name, or one that exists by folder or git URL."""

    name: Optional[str] = None
    source: Optional[str] = None


class BackupIn(BaseModel):
    store: str
    remote: Optional[str] = None
    allow_public: bool = False


class RegisterIn(BaseModel):
    source: str
    store: str
    id: Optional[str] = None


class MoveIn(BaseModel):
    source: str
    repo: str
    target: str
    force: bool = False


class ExamplesIn(BaseModel):
    pick: Optional[list[str]] = None


def _host(value: str) -> Optional[str]:
    try:
        return urlsplit(value).hostname
    except ValueError:
        return None


def create_app(repo, settings: Settings, chat: Optional[ChatService] = None) -> FastAPI:
    roadmaps = chat.roadmaps if chat else RoadmapTool(settings.store_command, store_dir=settings.store_dirs, default=settings.store_command_is_default)
    chat = chat or ChatService(repo, settings, roadmaps)
    chatlog = ChatLog(repo, settings.workspace_id)
    board = Board(roadmaps)
    setup = SetupService(chat.roadmaps, chat)

    @asynccontextmanager
    async def lifespan(_):
        yield
        setup.shutdown()
        await chat.shutdown()  # no agent process outlives the engine

    app = FastAPI(title="openspec-ui engine", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if _host("//" + request.headers.get("host", "")) not in LOCAL_HOSTS or (origin and _host(origin) not in LOCAL_HOSTS):
            return JSONResponse({"detail": "the engine only serves this machine"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ChatError)
    async def _chat_error(_, exc: ChatError):
        return JSONResponse({"detail": str(exc)}, status_code=409 if isinstance(exc, ChatBusy) else 422)

    @app.exception_handler(LogError)
    async def _log_error(_, exc: LogError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(SetupError)
    async def _setup_error(_, exc: SetupError):
        return JSONResponse({"detail": str(exc)}, status_code=409 if isinstance(exc, SetupBusy) else 400)

    @app.exception_handler(DecisionError)
    @app.exception_handler(SettingsError)
    @app.exception_handler(RunnerUnavailable)
    @app.exception_handler(RoadmapError)
    async def _env_error(_, exc: Exception):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    # roadmaps: reading never writes; only refresh, snapshot and the board run a generating command
    @app.get("/roadmap/repos")
    def roadmap_repos(fresh: bool = False):
        return roadmaps.repos(fresh)

    @app.get("/roadmap/tool")
    def roadmap_tool():
        """Which store command and checkout are in force (no subprocess, so pages may ask often)."""
        return roadmaps.info()

    @app.get("/roadmap")
    def roadmap(repo: str):
        return roadmaps.read(repo)

    @app.get("/roadmap/document")
    async def roadmap_document(repo: str, kind: str, name: str):
        return await chat.documents(repo, kind, name)

    @app.post("/roadmap/refresh")
    def refresh_roadmap(body: RepoIn):
        return roadmaps.refresh(body.repo)

    @app.post("/roadmap/snapshot", status_code=201)
    def snapshot_roadmap(body: SnapshotIn):
        return roadmaps.snapshot(body.repo, body.name)

    @app.post("/evidence")
    async def run_evidence(body: EvidenceIn):
        return await chat.evidence(body.repo, body.change)

    # the board of all repos: refreshes the roadmap files that are out of date, so it is a POST
    @app.post("/board/refresh")
    async def refresh_board():
        found = await asyncio.to_thread(board.read)
        return with_turns(found, chat.active())

    # the Console's chat; async, so turns and their pending requests are only touched on the event loop
    @app.get("/chat")
    async def chat_view(repo: str, change: Optional[str] = None, after: int = Query(-1)):
        return await chat.view(repo, change, after)

    @app.post("/chat/sync-now")
    async def chat_sync_now(body: AcceptAllIn):
        return await chat.sync_now(body.repo, body.on, body.change)

    @app.post("/chat/accept-all")
    async def chat_accept_all(body: AcceptAllIn):
        return await chat.accept_all(body.repo, body.on, body.change)

    @app.post("/chat/action", status_code=202)
    async def chat_action(body: ActionIn):
        return await chat.act(body.repo, body.action, body.change, body.name)

    @app.post("/chat/batch", status_code=202)
    async def chat_batch(body: BatchIn):
        return await chat.batch(body.repo, body.action, body.changes, body.change)

    @app.post("/chat/send", status_code=202)
    async def chat_send(body: SendIn):
        return await chat.send(body.repo, body.message, body.change, spec=body.spec.model_dump() if body.spec else None)

    @app.post("/chat/answer")
    async def chat_answer(body: ReplyIn):
        return chat.answer(body.repo, body.id, body.decision, body.answers)

    @app.post("/chat/stop")
    async def chat_stop(body: ConversationIn):
        return await chat.stop(body.repo, body.change)

    @app.post("/chat/new")
    async def chat_new(body: ConversationIn):
        return await chat.new_conversation(body.repo, body.change)

    # the worktree of an archived change
    @app.get("/worktree/check")
    async def worktree_check(repo: str, change: str):
        return await chat.worktree_check(repo, change)

    @app.post("/worktree/remove")
    async def worktree_remove(body: RemoveWorktreeIn):
        return await chat.worktree_remove(body.repo, body.change, body.seen)

    # decisions: kept in the repo's `openspec/decisions.yaml`
    @app.get("/decisions")
    async def get_decisions(repo: str):
        return await chat.decisions(repo)

    @app.post("/decisions/answer")
    async def decide(body: DecideIn):
        return await chat.decide(body.repo, body.id, body.answers)

    @app.post("/decisions/approve", status_code=201)
    async def approve(body: ApproveIn):
        return await chat.approve(body.repo, body.change, body.document, body.fingerprint)

    @app.post("/chat/request-change", status_code=202)
    async def request_change(body: RequestChangeIn):
        return await chat.request_change(body.repo, body.change, body.document, body.comment)

    # the Settings page: what is in force and where it comes from, and the choices the engine offers
    @app.get("/settings")
    def get_settings():
        app_settings = chat.app_settings
        error, values, audited = None, None, []
        try:
            values = app_settings.values()
            audited = app_settings.audited()
        except SettingsError as e:
            error = str(e)
        problem = chat.agent_problem()
        return {"values": values, "test_evidence": audited, "error": error, "file": str(app_settings.path), "choices": app_settings.choices(),
                "agents": agents(), "store": roadmaps.info(version=True), "sign_in": {"ok": problem is None, "problem": problem}}

    @app.put("/settings")
    def put_settings(body: SettingsIn):
        changes = {k: getattr(body, k) for k in body.model_fields_set if k in KEYS}
        chat.app_settings.update(changes)
        return get_settings()

    # setting up stores and repos; what changes something is a job that `GET /setup` reports
    @app.get("/setup")
    def get_setup():
        return setup.state()

    @app.get("/setup/backups")
    def setup_backups():
        return {"backups": setup.backups()}

    @app.post("/setup/store", status_code=202)
    def setup_store(body: StoreIn):
        return setup.connect(body.source) if body.source is not None else setup.create(body.name or "")

    @app.post("/setup/backup", status_code=202)
    def setup_backup(body: BackupIn):
        return setup.push(body.store, body.remote, body.allow_public)

    @app.post("/setup/preview")
    def setup_preview(body: RegisterIn):
        return setup.preview(body.source, body.store, body.id)

    @app.post("/setup/register", status_code=202)
    def setup_register(body: RegisterIn):
        return setup.register(body.source, body.store, body.id)

    @app.post("/setup/move/preview")
    def setup_move_preview(body: MoveIn):
        return setup.preview_move(body.source, body.repo, body.target, body.force)

    @app.post("/setup/move", status_code=202)
    def setup_move(body: MoveIn):
        return setup.move(body.source, body.repo, body.target, body.force)

    @app.post("/setup/examples", status_code=202)
    def setup_examples(body: ExamplesIn):
        return setup.examples(body.pick)

    @app.post("/setup/source", status_code=202)
    def setup_source():
        return setup.source()

    # the Chat Log: reading only
    @app.get("/log/sessions")
    def log_sessions(repo: Optional[str] = None, change: Optional[str] = None, since: Optional[str] = None,
                     q: Optional[str] = None, store: Optional[str] = None):
        only = {r["value"] for r in roadmaps.repos() if r["checkout"] == store} if store else None
        return chatlog.sessions(repo, change, since, q, only)

    @app.get("/log/sessions/{session_id}")
    def log_session(session_id: str):
        return chatlog.session(session_id)

    return app
