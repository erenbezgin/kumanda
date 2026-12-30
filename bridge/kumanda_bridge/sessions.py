"""Session registry: starts agent sessions, records every event, tracks state."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from . import checks
from . import rules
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

# How long an automatic approval mode lasts.
DURATION_TURN = "turn"        # until the current (or next) turn ends
DURATION_30M = "30m"
DURATION_SESSION = "session"  # until the session closes
DURATIONS = (DURATION_TURN, DURATION_30M, DURATION_SESSION)
TIMED_SECONDS = 30 * 60
_MODE_TIMER_RETRY = timedelta(milliseconds=20)


@dataclass(frozen=True)
class ApprovalMode:
    mode: str = rules.MODE_ASK
    duration: str | None = None
    expires_at: datetime | None = None

    def to_json(self) -> dict[str, Any]:
        expires = self.expires_at.isoformat(timespec="milliseconds").replace("+00:00", "Z") if self.expires_at else None
        return {"mode": self.mode, "duration": self.duration, "expiresAt": expires}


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
    resume: str | None = None  # Claude only: continue a copy of this conversation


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
        resume=launch.resume,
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
        check_runner: checks.CheckRunner = checks.run_check,
    ):
        self.config = config
        self.store = store
        self.hub = hub
        self.cli_path = cli_path
        self.registry = registry or AgentRegistry(config)
        self.broker = PermissionBroker(store, self.emit, hub.broadcast, config.permission_timeout_seconds)
        self.broker.auto = self._auto_decide
        self.rules = rules.RuleSet.from_config(
            config.never_auto_commands,
            config.never_auto_paths,
            protected_paths=rules.protected_paths_for_config(config),
        )
        self.verifier = checks.VerificationManager(self.emit, runner=check_runner)
        self._factory = session_factory
        self._sessions: dict[str, AgentSession] = {}
        self._modes: dict[str, ApprovalMode] = {}
        self._mode_timers: dict[str, asyncio.TimerHandle] = {}
        self._turn_mutated: set[str] = set()
        self._turn_status: dict[str, str | None] = {}

    # --------------------------------------------------------------- events

    def emit(self, session_id: str, update: Mapping[str, Any]) -> dict[str, Any]:
        """Persist one session/update (assigning its seq) and send it to every client."""
        kind = update["sessionUpdate"]
        if kind == s.TOOL_CALL and update.get("kind") in checks.MUTATING_TOOL_KINDS:
            self._turn_mutated.add(session_id)
        elif kind == s.TURN_END:
            self._turn_status[session_id] = update.get("status")
        message = s.session_update(session_id, update)
        params = message["params"]
        params["seq"] = self.store.append_event(session_id, kind, params["ts"], message)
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
    def _info(row: Mapping[str, Any], *, defined_checks: Mapping[str, checks.Check] | None = None) -> dict[str, Any]:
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
            "approvalMode": {
                "mode": row.get("approval_mode") or rules.MODE_ASK,
                "duration": row.get("approval_duration"),
                "expiresAt": row.get("approval_expires_at"),
            },
            "verification": {
                "defined": bool(defined_checks and checks.match_root(row["cwd"], defined_checks) is not None),
            },
        }

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        defined = checks.load(self.config.data_dir)
        return [
            {**self._info(r, defined_checks=defined), **self.store.session_digest(r["id"])}
            for r in self.store.list_sessions(limit)
        ]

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
        if state == s.STATE_IDLE:  # a new session, or a check set or removed since the last turn
            row = self.store.get_session(session_id) or {}
            check = checks.match_root(row.get("cwd") or "", checks.load(self.config.data_dir))
            extra["verification"] = {"defined": check is not None}
        self.emit(session_id, {"sessionUpdate": s.SESSION_STATE, "state": state, **extra})

    def _mark_closed(self, session_id: str, reason: str, message: str | None = None) -> None:
        self._drop_mode(session_id)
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
        resume: str | None = None,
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
        if resume and agent != CLAUDE:
            raise InvalidSessionOption("only Claude conversations can be continued")
        if not chosen.available:
            raise AgentStartError(chosen.message)
        session_id = f"sess_{uuid.uuid4().hex}"
        self.store.create_session(session_id, agent, real_cwd, s.utc_now(), backend=chosen.id, model=model,
                                  effort=effort)
        session = self._factory(self, session_id, real_cwd, Launch(agent, chosen, model, effort, resume))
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
        origin = {"resumedFrom": resume} if resume else {}
        self._set_state(session_id, s.STATE_IDLE, agent=agent, cwd=real_cwd, **options, **origin)
        log.info("session %s (%s via %s, model %s, effort %s) started in %s", session_id, agent, chosen.id,
                 options["model"] or "default", effort or "default", real_cwd)
        return {"sessionId": session_id, "cwd": real_cwd, **options}

    def _on_runner_exit(self, session_id: str) -> None:
        # Runner ended without session/close (CLI crashed or exited).
        if self._sessions.pop(session_id, None) is not None:
            self.verifier.trigger_cancel(session_id)
            self._turn_mutated.discard(session_id)
            self._turn_status.pop(session_id, None)
            self._mark_closed(session_id, CLOSED_AGENT_EXITED)

    def open_folders(self) -> list[str]:
        """Where the open sessions run."""
        records = (self.store.get_session(session_id) for session_id in self._sessions)
        return [record["cwd"] for record in records if record]

    def prompt(self, session_id: str, text: str) -> asyncio.Future[dict[str, Any]]:
        session = self._get(session_id)
        future = session.submit_prompt(text)  # raises SessionBusy / SessionClosed
        self.verifier.trigger_cancel(session_id)
        self._turn_mutated.discard(session_id)
        self._turn_status.pop(session_id, None)
        self.emit(session_id, {"sessionUpdate": s.USER_MESSAGE_CHUNK, "content": s.text_content(text)})
        self._set_state(session_id, s.STATE_RUNNING)
        future.add_done_callback(lambda f: self._after_turn(session_id, f))
        return future

    def _after_turn(self, session_id: str, future: asyncio.Future[dict[str, Any]]) -> None:
        status = self._turn_status.pop(session_id, None)
        if status is None and not future.cancelled() and future.exception() is None:
            result = future.result()
            if isinstance(result, Mapping):
                status = result.get("status")
        mutated = session_id in self._turn_mutated
        self._turn_mutated.discard(session_id)
        session = self._sessions.get(session_id)
        if session is not None and not (session.closing or session.closed):
            if self._modes.get(session_id, ApprovalMode()).duration == DURATION_TURN:
                self._apply_mode(session_id, ApprovalMode(), reason="turn_end")
            self._set_state(session_id, s.STATE_IDLE)
            if status == s.STATUS_COMPLETED and mutated:
                record = self.store.get_session(session_id)
                if record is not None:
                    check = checks.match_root(record["cwd"], checks.load(self.config.data_dir))
                    if check is not None:
                        self.verifier.start(session_id, check)

    async def run_verification(self, session_id: str) -> checks.CheckOutcome:
        """Re-run the PC-defined check command for an open session; never accepts client commands."""
        session = self._get(session_id)
        if session.busy:
            from .errors import SessionBusy

            raise SessionBusy(session_id)
        record = self.store.get_session(session_id)
        if record is None:
            raise SessionNotFound(session_id)
        check = checks.match_root(record["cwd"], checks.load(self.config.data_dir))
        if check is None:
            raise ValueError("bu proje klasörü için tanımlı kontrol komutu yok")
        return await self.verifier.run(session_id, check)

    # ------------------------------------------------------ approval modes

    def approval_mode(self, session_id: str) -> ApprovalMode:
        mode = self._modes.get(session_id, ApprovalMode())
        if mode.expires_at is not None and datetime.now(timezone.utc) >= mode.expires_at:
            self._apply_mode(session_id, ApprovalMode(), reason="expired")
            return ApprovalMode()
        return mode

    def _auto_decide(self, session_id: str, tool_call: Mapping[str, Any],
                     extra: Mapping[str, Any] | None) -> rules.Verdict | None:
        mode = self.approval_mode(session_id)
        record = self.store.get_session(session_id)
        if record is None:
            return None
        return rules.refused(tool_call, record["cwd"], self.rules) or rules.evaluate(
            tool_call, extra, agent=record["agent"], mode=mode.mode, cwd=record["cwd"], rules=self.rules)

    def allowed_modes(self, agent: str) -> list[str]:
        return rules.modes_for(agent, self.config.max_approval_mode)

    def set_approval_mode(self, session_id: str, mode: str, duration: str | None = None) -> dict[str, Any]:
        """Change a session's approval mode; pending requests the new mode allows are approved."""
        if session_id not in self._sessions:
            raise SessionNotFound(session_id)
        record = self.store.get_session(session_id)
        assert record is not None
        if mode not in rules.MODE_RANK:
            raise InvalidSessionOption(f"unknown approval mode {mode!r}; one of: {', '.join(rules.MODE_RANK)}")
        if mode not in self.allowed_modes(record["agent"]):
            raise InvalidSessionOption(f"approval mode {mode!r} is not allowed for {record['agent']} "
                                       f"(config approvals.max_mode = {self.config.max_approval_mode!r})")
        if mode == rules.MODE_ASK:
            chosen = ApprovalMode()
        else:
            duration = duration or DURATION_SESSION
            if duration not in DURATIONS:
                raise InvalidSessionOption(f"unknown duration {duration!r}; one of: {', '.join(DURATIONS)}")
            expires = datetime.now(timezone.utc) + timedelta(seconds=TIMED_SECONDS) if duration == DURATION_30M else None
            chosen = ApprovalMode(mode, duration, expires)
        self._apply_mode(session_id, chosen, reason="client")
        approved = self.broker.reevaluate(session_id) if chosen.mode != rules.MODE_ASK else 0
        log.info("session %s: approval mode %s (%s), %d pending approved", session_id, chosen.mode,
                 chosen.duration, approved)
        return chosen.to_json()

    def _apply_mode(self, session_id: str, mode: ApprovalMode, *, reason: str) -> None:
        timer = self._mode_timers.pop(session_id, None)
        if timer is not None:
            timer.cancel()
        previous = self._modes.get(session_id, ApprovalMode())
        if mode == ApprovalMode():
            self._modes.pop(session_id, None)
        else:
            self._modes[session_id] = mode
        if mode.expires_at is not None:
            self._arm_mode_timer(session_id, mode.expires_at)
        info = mode.to_json()
        self.store.update_session(session_id, approval_mode=mode.mode, approval_duration=info["duration"],
                                  approval_expires_at=info["expiresAt"])
        if mode != previous or reason == "client":
            self.emit(session_id, {"sessionUpdate": s.APPROVAL_MODE, **info, "reason": reason})

    def _arm_mode_timer(self, session_id: str, expires_at: datetime) -> None:
        delay = max(0.0, (expires_at - datetime.now(timezone.utc)).total_seconds())
        self._mode_timers[session_id] = asyncio.get_running_loop().call_later(
            delay, self._on_mode_timer, session_id)

    def _on_mode_timer(self, session_id: str) -> None:
        # The loop clock can fire a few ms before the wall clock reaches expires_at (seen on
        # Windows); re-arm then, or clients would never hear that the mode ended.
        mode = self.approval_mode(session_id)
        if mode.expires_at is not None:
            self._arm_mode_timer(session_id, max(mode.expires_at, datetime.now(timezone.utc) + _MODE_TIMER_RETRY))

    def _drop_mode(self, session_id: str) -> None:
        timer = self._mode_timers.pop(session_id, None)
        if timer is not None:
            timer.cancel()
        self._modes.pop(session_id, None)

    async def cancel(self, session_id: str) -> bool:
        return await self._get(session_id).cancel()

    async def close(self, session_id: str, reason: str = CLOSED_BY_CLIENT) -> None:
        session = self._sessions.pop(session_id, None)
        if session is None:
            if self.store.get_session(session_id) is None:
                raise SessionNotFound(session_id)
            return  # already closed
        await self.verifier.cancel(session_id)
        await session.close()
        self._turn_mutated.discard(session_id)
        self._turn_status.pop(session_id, None)
        self._mark_closed(session_id, reason)
        log.info("session %s closed (%s)", session_id, reason)

    async def close_all(self, reason: str = CLOSED_BRIDGE_SHUTDOWN) -> None:
        await self.verifier.cancel_all()
        for session_id in list(self._sessions):
            with suppress(Exception):
                await self.close(session_id, reason)
