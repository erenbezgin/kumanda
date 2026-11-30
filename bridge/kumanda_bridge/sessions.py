"""Session registry: starts agent sessions, records every event, tracks state."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any, Protocol

from . import schema as s
from .agents import CLAUDE, CODEX, GEMINI, GEMINI_CLI, AgentRegistry, AgentStatus
from .config import Config, resolve_session_cwd
from .errors import AgentStartError, SessionNotFound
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


SessionFactory = Callable[["SessionManager", str, str, AgentStatus], AgentSession]


def agent_session_factory(manager: SessionManager, session_id: str, cwd: str, status: AgentStatus) -> AgentSession:
    """Start the adapter for ``status.id``; ``status.command`` says how to run its CLI."""
    emit = lambda update: manager.emit(session_id, update)  # noqa: E731
    on_agent_info = lambda info: manager.on_agent_info(session_id, info)  # noqa: E731
    if status.id == CODEX:
        from .adapters.codex import CodexSession

        return CodexSession(session_id=session_id, cwd=cwd, command=status.command, broker=manager.broker,
                            emit=emit, on_agent_info=on_agent_info)
    if status.id == GEMINI:
        from .adapters.acp import GeminiSession

        gemini_cli = status.backend(GEMINI_CLI)
        command = gemini_cli.command if gemini_cli else status.command
        return GeminiSession(session_id=session_id, cwd=cwd, command=command, broker=manager.broker,
                             emit=emit, on_agent_info=on_agent_info)
    from .adapters.claude import ClaudeSession

    return ClaudeSession(
        session_id=session_id,
        cwd=cwd,
        cli_path=status.command[0] if status.command else manager.cli_path,
        setting_sources=manager.config.setting_sources,
        permission_mode=manager.config.permission_mode,
        broker=manager.broker,
        emit=emit,
        on_agent_info=on_agent_info,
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

    async def new_session(self, cwd: object, agent: str = CLAUDE) -> dict[str, Any]:
        real_cwd = resolve_session_cwd(cwd, self.config.allowed_roots)  # raises PathNotAllowed
        status = self.registry.get(agent, fresh=True)
        if status is None:
            raise AgentStartError(f"unknown agent: {agent}")
        if agent == GEMINI:  # until the Antigravity adapter: only Gemini CLI
            backend = status.backend(GEMINI_CLI)
            if backend is not None and not backend.available:
                raise AgentStartError(backend.message)
        if not status.available:
            raise AgentStartError(status.message)
        session_id = f"sess_{uuid.uuid4().hex}"
        self.store.create_session(session_id, agent, real_cwd, s.utc_now())
        session = self._factory(self, session_id, real_cwd, status)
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
        self._set_state(session_id, s.STATE_IDLE, agent=agent, cwd=real_cwd)
        log.info("session %s (%s) started in %s", session_id, agent, real_cwd)
        return {"sessionId": session_id, "cwd": real_cwd}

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
