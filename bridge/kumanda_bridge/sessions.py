"""Session registry: starts agent sessions, records every event, tracks state."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Protocol

from . import schema as s
from .agents import ANTIGRAVITY, CLAUDE, CODEX_CLI, DEFAULT_BACKEND, GEMINI_CLI, AgentRegistry, Backend
from .config import Config, resolve_session_cwd
from .errors import AgentStartError, InvalidSessionOption, SessionNotFound
from .hub import Hub
from .permissions import BY_BRIDGE_RESTART, BY_SESSION_CLOSED, PermissionBroker
from .store import Store

log = logging.getLogger(__name__)

CLOSED_BY_CLIENT = "client"
CLOSED_AGENT_EXITED = "agent_exited"
CLOSED_BRIDGE_SHUTDOWN = "bridge_shutdown"
CLOSED_START_FAILED = "start_failed"


class AgentSession(Protocol):
    """What the manager needs from an adapter session (see adapters/claude.py)."""

    task: asyncio.Task[None] | None
    busy: bool
    closing: bool
    closed: bool

    async def start(self) -> None: ...
    def submit_prompt(self, text: str) -> asyncio.Future[dict[str, Any]]: ...
    async def cancel(self) -> bool: ...
    async def close(self) -> None: ...


@dataclass(frozen=True)
class Launch:
    """What to start: the agent, the backend that runs it, and the chosen model and effort."""

    agent: str
    backend: Backend
    model: str | None = None  # None: the backend's own default
    effort: str | None = None


SessionFactory = Callable[["SessionManager", str, str, Launch], AgentSession]


def agent_session_factory(manager: SessionManager, session_id: str, cwd: str, launch: Launch) -> AgentSession:
    """Start the adapter for ``launch.backend``; its ``command`` says how to run the CLI."""
    common: dict[str, Any] = {
        "session_id": session_id,
        "cwd": cwd,
        "broker": manager.broker,
        "emit": lambda update: manager.emit(session_id, update),
        "on_agent_info": lambda info: manager.on_agent_info(session_id, info),
        "model": launch.model,
        "effort": launch.effort,
    }
    command = launch.backend.command
    if launch.backend.id == CODEX_CLI:
        from .adapters.codex import CodexSession

        return CodexSession(command=command, **common)
    if launch.backend.id == GEMINI_CLI:
        from .adapters.acp import GeminiSession

        return GeminiSession(command=command, **common)
    if launch.backend.id == ANTIGRAVITY:
        from .adapters.acp import AntigravitySession

        return AntigravitySession(command=command, **common)
    from .adapters.claude import ClaudeSession

    return ClaudeSession(
        cli_path=command[0] if command else manager.cli_path,
        setting_sources=manager.config.setting_sources,
        permission_mode=manager.config.permission_mode,
        **common,
    )


class SessionManager:
    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        hub: Hub,
        cli_path: str | None,
        session_factory: SessionFactory = agent_session_factory,
        registry: AgentRegistry | None = None,
    ):
        self.config = config
        self.store = store
        self.hub = hub
        self.cli_path = cli_path
        self.registry = registry or AgentRegistry(config)
        self.broker = PermissionBroker(store, self.emit, hub.broadcast, config.permission_timeout_seconds)
        self._factory = session_factory
        self._sessions: dict[str, AgentSession] = {}

    # --------------------------------------------------------------- events

    def emit(self, session_id: str, update: Mapping[str, Any]) -> dict[str, Any]:
        """Persist one session/update (assigning its seq) and send it to every client."""
        message = s.session_update(session_id, update)
        params = message["params"]
        params["seq"] = self.store.append_event(session_id, update["sessionUpdate"], params["ts"], message)
        self.hub.broadcast(message)
        return message

    def on_agent_info(self, session_id: str, info: Mapping[str, Any]) -> None:
        if info.get("agentSessionId"):
            self.store.update_session(session_id, agent_session_id=info["agentSessionId"])
        model = info.get("model")
        if isinstance(model, str) and model:
            record = self.store.get_session(session_id)
            if record is not None and not record.get("model"):  # no choice made: show what it runs
                self.store.update_session(session_id, model=model)

    def recover(self) -> None:
        """At startup: whatever a previous run left open is gone."""
        stale = self.broker.resolve_all_stale()
        sessions = self.store.open_sessions()
        for record in sessions:
            self._mark_closed(record["id"], BY_BRIDGE_RESTART)
        if stale or sessions:
            log.info("recovered after restart: %d session(s) closed, %d approval(s) expired", len(sessions), stale)

    # ------------------------------------------------------------- queries

    @staticmethod
    def _info(row: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "sessionId": row["id"],
            "agent": row["agent"],
            "cwd": row["cwd"],
            "state": row["state"],
            "createdAt": row["created_at"],
            "closedAt": row["closed_at"],
            "closeReason": row["close_reason"],
            "agentSessionId": row["agent_session_id"],
            "backend": row.get("backend") or DEFAULT_BACKEND.get(row["agent"], row["agent"]),
            "model": row.get("model"),
            "effort": row.get("effort"),
        }

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        return [self._info(r) for r in self.store.list_sessions(limit)]

    def history(self, session_id: str, before_seq: int | None, limit: int) -> tuple[list[dict[str, Any]], bool]:
        """Stored ``session/update`` params of one session (open or closed), oldest first."""
        if self.store.get_session(session_id) is None:
            raise SessionNotFound(session_id)
        events, has_more = self.store.session_events_page(session_id, before_seq, limit)
        return [event["params"] for event in events], has_more

    def _get(self, session_id: str) -> AgentSession:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        return session

    # ----------------------------------------------------------- lifecycle

    def _set_state(self, session_id: str, state: str, **extra: Any) -> None:
        self.store.update_session(session_id, state=state)
        self.emit(session_id, {"sessionUpdate": s.SESSION_STATE, "state": state, **extra})

    def _mark_closed(self, session_id: str, reason: str, message: str | None = None) -> None:
        self.broker.resolve_session(session_id, BY_SESSION_CLOSED)
        self.store.update_session(session_id, closed_at=s.utc_now(), close_reason=reason)
        extra: dict[str, Any] = {"reason": reason}
        if message:
            extra["message"] = message
        self._set_state(session_id, s.STATE_CLOSED, **extra)

    async def new_session(
        self,
        cwd: object,
        agent: str = CLAUDE,
        *,
        backend: str | None = None,
        model: str | None = None,
        effort: str | None = None,
    ) -> dict[str, Any]:
        real_cwd = resolve_session_cwd(cwd, self.config.allowed_roots)  # raises PathNotAllowed
        status = self.registry.get(agent, fresh=True)
        if status is None:
            raise AgentStartError(f"unknown agent: {agent}")
        chosen = status.backend(backend)
        if chosen is None:
            known = ", ".join(b.id for b in status.all_backends())
            raise InvalidSessionOption(f"unknown backend {backend!r} for {agent}; supported: {known}")
        if effort and chosen.id == GEMINI_CLI:
            raise InvalidSessionOption("Gemini CLI has no effort setting")
        if not chosen.available:
            raise AgentStartError(chosen.message)
        session_id = f"sess_{uuid.uuid4().hex}"
        self.store.create_session(session_id, agent, real_cwd, s.utc_now(), backend=chosen.id, model=model,
                                  effort=effort)
        session = self._factory(self, session_id, real_cwd, Launch(agent, chosen, model, effort))
        self._sessions[session_id] = session
        try:
            await session.start()
        except Exception as e:
            self._sessions.pop(session_id, None)
            log.warning("session %s failed to start: %s", session_id, e)
            self._mark_closed(session_id, CLOSED_START_FAILED, str(e))
            raise AgentStartError(str(e)) from e
        if session.task is not None:
            session.task.add_done_callback(lambda _t: self._on_runner_exit(session_id))
        record = self.store.get_session(session_id) or {}
        options = {"backend": chosen.id, "model": record.get("model"), "effort": effort}
        self._set_state(session_id, s.STATE_IDLE, agent=agent, cwd=real_cwd, **options)
        log.info("session %s (%s via %s, model %s, effort %s) started in %s", session_id, agent, chosen.id,
                 options["model"] or "default", effort or "default", real_cwd)
        return {"sessionId": session_id, "cwd": real_cwd, **options}

    def _on_runner_exit(self, session_id: str) -> None:
        # Runner ended without session/close (CLI crashed or exited).
        if self._sessions.pop(session_id, None) is not None:
            self._mark_closed(session_id, CLOSED_AGENT_EXITED)

    def prompt(self, session_id: str, text: str) -> asyncio.Future[dict[str, Any]]:
        session = self._get(session_id)
        future = session.submit_prompt(text)  # raises SessionBusy / SessionClosed
        self.emit(session_id, {"sessionUpdate": s.USER_MESSAGE_CHUNK, "content": s.text_content(text)})
        self._set_state(session_id, s.STATE_RUNNING)
        future.add_done_callback(lambda _f: self._after_turn(session_id))
        return future

    def _after_turn(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is not None and not (session.closing or session.closed):
            self._set_state(session_id, s.STATE_IDLE)

    async def cancel(self, session_id: str) -> bool:
        return await self._get(session_id).cancel()

    async def close(self, session_id: str, reason: str = CLOSED_BY_CLIENT) -> None:
        session = self._sessions.pop(session_id, None)
        if session is None:
            if self.store.get_session(session_id) is None:
                raise SessionNotFound(session_id)
            return  # already closed
        await session.close()
        self._mark_closed(session_id, reason)
        log.info("session %s closed (%s)", session_id, reason)

    async def close_all(self, reason: str = CLOSED_BRIDGE_SHUTDOWN) -> None:
        for session_id in list(self._sessions):
            with suppress(Exception):
                await self.close(session_id, reason)
