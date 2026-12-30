"""FastAPI app: the JSON-RPC-over-WebSocket protocol (SCHEMA.md) and the test page."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse

from . import __version__
from . import schema as s
from . import conversations, server_files, server_terminal
from .agents import AGENT_IDS
from .catalog import ModelCatalog, agents_json
from .config import Config, PathNotAllowed, list_folders
from .errors import AgentStartError, InvalidSessionOption, SessionBusy, SessionClosed, SessionNotFound
from . import gitview
from .hub import Connection, Hub
from .identity import LOGIN_HEADER, VIA_TAILSCALE_SCOPE_KEY, TailscaleGuard, TailscaleIdentityMiddleware
from .ides import Ide, IdeNotAvailable, open_in_ide
from .permissions import BY_CLIENT, Decision
from .presence import is_loopback_peer
from .security import read_token, verify_token
from .server_features import Features
from .sessions import CLOSED_BRIDGE_SHUTDOWN, CLOSED_BY_CLIENT, SessionManager
from .store import Store

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
AUTH_TIMEOUT_SECONDS = 10.0
# How often the token file is checked for a `rotate-token` from another process.
TOKEN_WATCH_SECONDS = 2.0
FAILED_AUTH_DELAY_SECONDS = 0.5
CLOSE_UNAUTHORIZED = 4401
CLOSE_AUTH_TIMEOUT = 4408
HISTORY_DEFAULT_LIMIT = 200
HISTORY_MAX_LIMIT = 1000
TEST_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self' ws: wss:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


@dataclass
class Bridge:
    config: Config
    token: str
    store: Store
    hub: Hub
    manager: SessionManager
    catalog: ModelCatalog = field(default_factory=ModelCatalog)
    ides: list[Ide] = field(default_factory=list)
    # Where the token lives; watched so `rotate-token` takes effect while running.
    token_dir: Path | None = None
    # None: ask Windows. Elevated bridges refuse file changes and the terminal.
    elevated: bool | None = None
    # Extra TerminalManager arguments; tests put a fake PTY here.
    terminal_options: dict[str, Any] = field(default_factory=dict)
    # Extra Presence arguments; tests inject a clock or ttl here.
    presence_options: dict[str, Any] = field(default_factory=dict)
    # Set by create_app when a TailscaleGuard is attached.
    tailscale_port: int | None = field(default=None, init=False)
    # Switches, uploads and terminals; set by create_app.
    features: Features | None = field(default=None, init=False)

    def ensure_features(self) -> Features:
        if self.features is None:
            self.features = Features(self)
        return self.features

    def agents(self, *, fresh: bool = False) -> list[dict[str, Any]]:
        """Agent statuses with each backend's models; starts fetching stale model lists."""
        statuses = self.manager.registry.statuses(fresh=fresh)
        self.catalog.refresh([b for status in statuses for b in status.all_backends()])
        agents = agents_json(statuses, self.catalog)
        for agent in agents:
            agent["approvalModes"] = self.manager.allowed_modes(agent["id"])
        return agents


_INVALID_JSON = object()


def _loads(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return _INVALID_JSON


def _session_id(params: dict[str, Any]) -> str:
    session_id = params.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        raise s.RpcError(s.INVALID_PARAMS, "sessionId is required")
    return session_id


_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,119}")
# Reasoning levels the agents use (Claude, Codex, agy); each backend takes a subset.
EFFORT_LEVELS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"})


def _option(params: dict[str, Any], key: str) -> str | None:
    value = params.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise s.RpcError(s.INVALID_PARAMS, f"{key} must be a string")
    return value


def session_options(params: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """``backend``, ``model`` and ``effort`` of session/new, checked.

    A model id goes onto a command line (Gemini CLI's ``-m``), so it must look
    like one: no leading dash, no spaces or shell characters.
    """
    backend, model, effort = _option(params, "backend"), _option(params, "model"), _option(params, "effort")
    if model is not None and not _MODEL_ID.fullmatch(model):
        raise s.RpcError(s.INVALID_PARAMS, f"invalid model id: {model!r}")
    if effort is not None and effort not in EFFORT_LEVELS:
        raise s.RpcError(s.INVALID_PARAMS, f"unknown effort {effort!r}; one of: {', '.join(sorted(EFFORT_LEVELS))}")
    return backend, model, effort


def _is_int(value: object, *, minimum: int, maximum: int | None = None) -> bool:
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return value >= minimum and (maximum is None or value <= maximum)


def _is_via_tailscale(websocket: Any, tailscale_port: int | None) -> bool:
    """True if this connection came through the Tailscale listener or proxy headers (fail closed)."""
    scope = getattr(websocket, "scope", None)
    if not isinstance(scope, dict):
        return True
    if scope.get(VIA_TAILSCALE_SCOPE_KEY):
        return True
    if tailscale_port is not None:
        server = scope.get("server")
        if not server or len(server) < 2 or isinstance(server[1], bool) or not isinstance(server[1], int):
            return True
        if server[1] == tailscale_port:
            return True
    for key, _value in scope.get("headers") or ():
        if key.lower() in (LOGIN_HEADER, b"x-forwarded-for"):
            return True
    return False


class ClientConnection:
    """Protocol handling for one WebSocket client."""

    def __init__(self, bridge: Bridge, websocket: WebSocket):
        self.bridge = bridge
        self.websocket = websocket
        self.conn = Connection(websocket, max_queue=max(2000, bridge.config.replay_limit + 1000))
        self._tasks: set[asyncio.Task[None]] = set()
        # The real TCP peer: uvicorn runs with proxy_headers off (__main__.server_config).
        peer = getattr(websocket, "client", None)
        self.peer_host: str | None = peer.host if peer else None
        self._via_tailscale = _is_via_tailscale(websocket, bridge.tailscale_port)
        self._is_island = False
        bridge.ensure_features()
        self._token: str | None = None  # the one this client authenticated with
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[Any]]] = {
            s.M_INITIALIZE: self._initialize_again,
            s.M_SESSION_NEW: self._session_new,
            s.M_SESSION_PROMPT: self._session_prompt,
            s.M_SESSION_CANCEL: self._session_cancel,
            s.M_SESSION_CLOSE: self._session_close,
            s.M_SESSION_LIST: self._session_list,
            s.M_SESSION_HISTORY: self._session_history,
            s.M_CONVERSATIONS_LIST: self._conversations_list,
            s.M_CONVERSATIONS_READ: self._conversations_read,
            s.M_FOLDERS_LIST: self._folders_list,
            s.M_AGENTS_LIST: self._agents_list,
            s.M_IDE_OPEN: self._ide_open,
            s.M_GIT_STATUS: self._git_status,
            s.M_GIT_LOG: self._git_log,
            s.M_GIT_DIFF: self._git_diff,
            s.M_SET_APPROVAL_MODE: self._set_approval_mode,
            s.M_VERIFICATION_RUN: self._verification_run,
            s.M_PRESENCE_SET: self._presence_set,
            **server_files.handlers(self),
            **server_terminal.handlers(self),
        }

    # ----------------------------------------------------------- transport

    async def _receive_text(self) -> str | None:
        message = await self.websocket.receive()
        if message["type"] == "websocket.disconnect":
            return None
        text = message.get("text")
        return text if text is not None else ""  # binary frames are not part of the protocol

    async def run(self) -> None:
        await self.websocket.accept()
        hello = await self._authenticate()
        if hello is None:
            return
        request_id, params = hello
        features = self.bridge.features
        features.connect(self.conn, self.peer_host)
        self._welcome(request_id, params)
        sender = asyncio.create_task(self.conn.run_sender())
        try:
            while True:
                raw = await self._receive_text()
                if raw is None:
                    break
                self._dispatch(raw)
        finally:
            self.bridge.hub.remove(self.conn)
            self.conn.stop()
            try:
                await features.disconnect(self.conn.id)
            except Exception as e:
                log.warning("connection cleanup failed: %s", type(e).__name__)
            with suppress(Exception):
                await sender

    async def _authenticate(self) -> tuple[Any, dict[str, Any]] | None:
        try:
            raw = await asyncio.wait_for(self._receive_text(), AUTH_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            with suppress(Exception):
                await self.websocket.close(code=CLOSE_AUTH_TIMEOUT, reason="initialize timeout")
            return None
        if raw is None:
            return None
        message = _loads(raw)
        request_id = message.get("id") if isinstance(message, dict) else None
        params = message.get("params") if isinstance(message, dict) else None
        if (
            not isinstance(message, dict)
            or message.get("method") != s.M_INITIALIZE
            or not isinstance(params, dict)
            or not verify_token(self.bridge.token, params.get("token"))
        ):
            client = getattr(self.websocket.client, "host", "?")
            log.warning("rejected a WebSocket client without a valid token (%s)", client)
            await asyncio.sleep(FAILED_AUTH_DELAY_SECONDS)
            with suppress(Exception):
                error = s.error_response(request_id, s.AUTH_REQUIRED, "send initialize with a valid token first")
                await self.websocket.send_text(json.dumps(error))
                await self.websocket.close(code=CLOSE_UNAUTHORIZED, reason="unauthorized")
            return None
        self._token = self.bridge.token
        return request_id, params

    def _welcome(self, request_id: Any, params: dict[str, Any]) -> None:
        """Answer initialize, replay missed events and pending approvals, then go live.

        No await in here: nothing can be emitted between reading the replay and
        joining the hub, so the client sees every event exactly once, in order.
        """
        last_seq = params.get("lastSeq")
        if isinstance(last_seq, bool) or not isinstance(last_seq, int) or last_seq < 0:
            last_seq = None
        store, manager = self.bridge.store, self.bridge.manager
        replay = store.events_after(last_seq, self.bridge.config.replay_limit)
        missed = store.count_events_after(last_seq)
        pending = manager.broker.pending_requests()
        client_info = params.get("clientInfo")
        self._is_island = isinstance(client_info, dict) and client_info.get("kind") == "island"
        log.info("client %s connected (%s), replaying %d event(s)", self.conn.id, client_info, len(replay))
        self.conn.send(
            s.result_response(
                request_id,
                {
                    "protocolVersion": s.PROTOCOL_VERSION,
                    "agentInfo": {"name": "kumanda-bridge", "title": "kumanda bridge", "version": __version__},
                    "agents": self.bridge.agents(),
                    "ides": [ide.to_json() for ide in self.bridge.ides],
                    "sessions": manager.list_sessions(),
                    "latestSeq": store.latest_seq(),
                    "replay": {"count": len(replay), "truncated": missed > len(replay)},
                    "pendingPermissions": len(pending),
                    "permissionTimeoutSeconds": self.bridge.config.permission_timeout_seconds,
                    "maxApprovalMode": self.bridge.config.max_approval_mode,
                    "features": self.bridge.features.state(),
                    "presence": self.bridge.features.presence.state(),
                },
            )
        )
        for message in replay:
            self.conn.send(message)
        for request in pending:
            self.conn.send(request)
        self.bridge.hub.add(self.conn)

    # ------------------------------------------------------------ dispatch

    def _dispatch(self, raw: str) -> None:
        if self._token != self.bridge.token:
            return  # rotated: nothing more from this client while it is being cut
        message = _loads(raw)
        if message is _INVALID_JSON:
            self.conn.send(s.error_response(None, s.PARSE_ERROR, "invalid JSON"))
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != s.JSONRPC_VERSION:
            request_id = message.get("id") if isinstance(message, dict) else None
            self.conn.send(s.error_response(request_id, s.INVALID_REQUEST, "expected a JSON-RPC 2.0 object"))
            return
        method = message.get("method")
        if method is None:
            self._handle_response(message)
            return
        request_id = message.get("id")  # absent: a notification, no reply
        handler = self._handlers.get(method) if isinstance(method, str) else None
        if handler is None:
            if request_id is not None:
                self.conn.send(s.error_response(request_id, s.METHOD_NOT_FOUND, f"unknown method: {method}"))
            return
        params = message.get("params", {})
        if not isinstance(params, dict):
            if request_id is not None:
                self.conn.send(s.error_response(request_id, s.INVALID_PARAMS, "params must be an object"))
            return
        task = asyncio.create_task(self._invoke(handler, request_id, params))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _invoke(
        self, handler: Callable[[dict[str, Any]], Awaitable[Any]], request_id: Any, params: dict[str, Any]
    ) -> None:
        try:
            result = await handler(params)
        except s.RpcError as e:
            if request_id is not None:
                self.conn.send(s.error_response(request_id, e.code, e.message, e.data))
            return
        except Exception:
            log.exception("request handler failed")
            if request_id is not None:
                self.conn.send(s.error_response(request_id, s.INTERNAL_ERROR, "internal error"))
            return
        if request_id is not None:
            self.conn.send(s.result_response(request_id, result))

    def _handle_response(self, message: dict[str, Any]) -> None:
        """A client answering our session/request_permission."""
        permission_id = message.get("id")
        if not isinstance(permission_id, str) or not permission_id.startswith("perm_"):
            log.debug("ignoring a response with unknown id %r", permission_id)
            return
        broker = self.bridge.manager.broker
        if "error" in message:
            broker.resolve(permission_id, Decision(s.OPTION_DENY, BY_CLIENT, "the client returned an error"))
            return
        try:
            if not broker.respond(permission_id, message.get("result")):
                log.info("permission %s was already resolved; answer ignored", permission_id)
        except ValueError as e:
            log.warning("invalid answer for permission %s: %s", permission_id, e)

    # ------------------------------------------------------------ handlers

    def token_current(self) -> bool:
        """False once `rotate-token` has replaced the token this client signed in with."""
        return self._token == self.bridge.token

    async def _initialize_again(self, params: dict[str, Any]) -> Any:
        raise s.RpcError(s.INVALID_REQUEST, "already initialized")

    async def _session_new(self, params: dict[str, Any]) -> Any:
        agent = params.get("agent")
        if agent is None:
            agent = AGENT_IDS[0]
        if agent not in AGENT_IDS:
            raise s.RpcError(s.INVALID_PARAMS, f"unknown agent {agent!r}; supported: {', '.join(AGENT_IDS)}")
        backend, model, effort = session_options(params)
        cwd, resume = params.get("cwd"), params.get("resume")
        if resume is not None:  # the conversation decides the folder, not the client
            info = await self._conversation(lambda base, roots: conversations.find(base, resume, roots)[1])
            cwd = info["cwd"]
        try:
            return await self.bridge.manager.new_session(cwd, agent, backend=backend, model=model, effort=effort,
                                                         resume=resume)
        except InvalidSessionOption as e:
            raise s.RpcError(s.INVALID_PARAMS, str(e)) from e
        except PathNotAllowed as e:
            raise s.RpcError(s.PATH_NOT_ALLOWED, str(e)) from e
        except AgentStartError as e:
            raise s.RpcError(s.AGENT_START_FAILED, f"agent could not start: {e}") from e

    async def _session_prompt(self, params: dict[str, Any]) -> Any:
        session_id = _session_id(params)
        try:
            text = s.prompt_text(params.get("prompt"))
        except ValueError as e:
            raise s.RpcError(s.INVALID_PARAMS, str(e)) from e
        try:
            future = self.bridge.manager.prompt(session_id, text)
        except (SessionNotFound, SessionClosed) as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, f"no open session {session_id}") from e
        except SessionBusy as e:
            raise s.RpcError(s.SESSION_BUSY, "a prompt is already running in this session") from e
        end = await future  # ACP: the prompt response arrives when the turn ends
        return {"stopReason": end.get("stopReason"), "status": end.get("status")}

    async def _set_approval_mode(self, params: dict[str, Any]) -> Any:
        session_id = _session_id(params)
        mode, duration = _option(params, "mode"), _option(params, "duration")
        if mode is None:
            raise s.RpcError(s.INVALID_PARAMS, "mode is required")
        try:
            return self.bridge.manager.set_approval_mode(session_id, mode, duration)
        except SessionNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, f"no open session {session_id}") from e
        except InvalidSessionOption as e:
            raise s.RpcError(s.INVALID_PARAMS, str(e)) from e

    async def _verification_run(self, params: dict[str, Any]) -> Any:
        session_id = _session_id(params)
        try:
            outcome = await self.bridge.manager.run_verification(session_id)
        except SessionNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, f"no open session {session_id}") from e
        except SessionBusy as e:
            raise s.RpcError(s.SESSION_BUSY, "a prompt is already running in this session") from e
        except ValueError as e:
            raise s.RpcError(s.INVALID_PARAMS, str(e)) from e
        return outcome.to_json()

    async def _presence_set(self, params: dict[str, Any]) -> Any:
        if not self._is_island or self._via_tailscale or not is_loopback_peer(self.peer_host):
            raise s.RpcError(
                s.INVALID_REQUEST,
                "presence/set yalnızca bu bilgisayardan doğrudan bağlanan ada istemcisinden kabul edilir",
            )
        at_pc = params.get("atPc")
        if not isinstance(at_pc, bool):
            raise s.RpcError(s.INVALID_PARAMS, "atPc true ya da false olmalı")
        return self.bridge.features.presence.set(self.conn.id, at_pc)

    async def _session_cancel(self, params: dict[str, Any]) -> Any:
        try:
            return {"cancelled": await self.bridge.manager.cancel(_session_id(params))}
        except SessionNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, "no open session with that id") from e

    async def _session_close(self, params: dict[str, Any]) -> Any:
        try:
            await self.bridge.manager.close(_session_id(params), CLOSED_BY_CLIENT)
        except SessionNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, "unknown session") from e
        return {}

    async def _session_list(self, params: dict[str, Any]) -> Any:
        return {"sessions": self.bridge.manager.list_sessions()}

    async def _session_history(self, params: dict[str, Any]) -> Any:
        session_id = _session_id(params)
        before_seq = params.get("beforeSeq")
        if before_seq is not None and not _is_int(before_seq, minimum=1):
            raise s.RpcError(s.INVALID_PARAMS, "beforeSeq must be a positive integer")
        limit = params.get("limit", HISTORY_DEFAULT_LIMIT)
        if not _is_int(limit, minimum=1, maximum=HISTORY_MAX_LIMIT):
            raise s.RpcError(s.INVALID_PARAMS, f"limit must be between 1 and {HISTORY_MAX_LIMIT}")
        try:
            events, has_more = self.bridge.manager.history(session_id, before_seq, limit)
        except SessionNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, "unknown session") from e
        return {"events": events, "hasMore": has_more}

    async def _conversation(self, view: Callable[[Any, Any], Any]) -> Any:
        try:
            return await asyncio.to_thread(view, conversations.default_dir(), self.bridge.config.allowed_roots)
        except conversations.ConversationNotFound as e:
            raise s.RpcError(s.SESSION_NOT_FOUND, str(e)) from e
        except OSError as e:
            raise s.RpcError(s.INTERNAL_ERROR, "konuşma okunamadı") from e

    async def _conversations_list(self, params: dict[str, Any]) -> Any:
        own = frozenset(r["agent_session_id"] for r in self.bridge.store.list_sessions(1000) if r["agent_session_id"])
        return {"conversations": await self._conversation(
            lambda base, roots: conversations.list_conversations(base, roots, skip=own))}

    async def _conversations_read(self, params: dict[str, Any]) -> Any:
        before, after = params.get("before"), params.get("after")
        for value in (before, after):
            if value is not None and not _is_int(value, minimum=0):
                raise s.RpcError(s.INVALID_PARAMS, "before and after must be non-negative integers")
        return await self._conversation(lambda base, roots: conversations.read(
            base, params.get("conversationId"), roots, before=before, after=after))

    async def _agents_list(self, params: dict[str, Any]) -> Any:
        """Fresh statuses; with ``refresh: true`` waits for the model lists to be fetched again."""
        if params.get("refresh") is True:
            statuses = self.bridge.manager.registry.statuses(fresh=True)
            await self.bridge.catalog.refreshed([b for st in statuses for b in st.all_backends()], force=True)
        return {"agents": self.bridge.agents(fresh=True), "ides": [ide.to_json() for ide in self.bridge.ides]}

    async def _ide_open(self, params: dict[str, Any]) -> Any:
        try:
            return open_in_ide(params.get("path"), params.get("ide"), roots=self.bridge.config.allowed_roots,
                               ides=self.bridge.ides)
        except PathNotAllowed as e:
            raise s.RpcError(s.PATH_NOT_ALLOWED, str(e)) from e
        except IdeNotAvailable as e:
            raise s.RpcError(s.IDE_NOT_AVAILABLE, str(e)) from e
        except OSError as e:
            raise s.RpcError(s.IDE_NOT_AVAILABLE, f"IDE başlatılamadı: {e}") from e

    async def _in_repo(self, params: dict[str, Any], view: Callable[[str, str], Any]) -> Any:
        """Run a read-only git view for the repository at ``params.path`` in a worker thread."""
        git = gitview.find_git()
        if git is None:
            raise s.RpcError(s.GIT_FAILED, "git bulunamadı (PATH'te yok)")
        roots = self.bridge.config.allowed_roots

        def work() -> Any:
            return view(git, gitview.repo_root(git, params.get("path"), roots))

        try:
            return await asyncio.to_thread(work)
        except PathNotAllowed as e:
            raise s.RpcError(s.PATH_NOT_ALLOWED, str(e)) from e
        except gitview.NotARepository as e:
            raise s.RpcError(s.NOT_A_REPOSITORY, str(e)) from e
        except gitview.GitError as e:
            raise s.RpcError(s.GIT_FAILED, str(e)) from e
        except ValueError as e:
            raise s.RpcError(s.INVALID_PARAMS, str(e)) from e

    async def _git_status(self, params: dict[str, Any]) -> Any:
        ctx = self.bridge.features.ctx
        return await self._in_repo(params, lambda git, root: gitview.status(git, root, ctx=ctx))

    async def _git_log(self, params: dict[str, Any]) -> Any:
        limit = params.get("limit", gitview.LOG_DEFAULT_LIMIT)
        skip = params.get("skip", 0)
        if not _is_int(limit, minimum=1, maximum=gitview.LOG_MAX_LIMIT):
            raise s.RpcError(s.INVALID_PARAMS, f"limit must be between 1 and {gitview.LOG_MAX_LIMIT}")
        if not _is_int(skip, minimum=0):
            raise s.RpcError(s.INVALID_PARAMS, "skip must be a non-negative integer")
        result = await self._in_repo(params, lambda git, root: gitview.log(git, root, limit=limit, skip=skip))
        gitview.mark_sessions(result["commits"], self.bridge.store.list_sessions(1000), result["root"])
        return result

    async def _git_diff(self, params: dict[str, Any]) -> Any:
        commit, file = params.get("commit"), params.get("file")
        result = await self._in_repo(params, lambda git, root: gitview.diff(
            git, root, commit=commit, file=file, ctx=self.bridge.features.ctx))
        if result.get("commit"):
            gitview.mark_sessions([result["commit"]], self.bridge.store.list_sessions(1000), result["root"])
        return result

    async def _folders_list(self, params: dict[str, Any]) -> Any:
        try:
            # Off the event loop: listing a folder on a slow or network drive can block.
            return await asyncio.to_thread(list_folders, params.get("path"), self.bridge.config.allowed_roots)
        except PathNotAllowed as e:
            raise s.RpcError(s.PATH_NOT_ALLOWED, str(e)) from e


async def watch_token(bridge: Bridge) -> None:
    """Switch to a token written by `rotate-token` and cut every client using the old one."""
    assert bridge.token_dir is not None
    while True:
        await asyncio.sleep(TOKEN_WATCH_SECONDS)
        new = await asyncio.to_thread(read_token, bridge.token_dir)
        if new is None or new == bridge.token:
            continue
        bridge.token = new
        try:
            await bridge.features.token_rotated()  # terminals and uploads end first
        except Exception:
            log.exception("cleanup after a token rotation failed")
        count = await bridge.hub.close_all(CLOSE_UNAUTHORIZED, "token rotated")
        log.warning("Token yenilendi: eski token artık geçersiz, %d bağlantı kesildi. Telefonu yeniden eşleştirin.",
                    count)


def create_app(bridge: Bridge, tailscale: TailscaleGuard | None = None) -> FastAPI:
    """The bridge's ASGI app; with ``tailscale``, connections on its port must pass that guard."""
    bridge.tailscale_port = tailscale.port if tailscale is not None else None
    bridge.ensure_features()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        bridge.manager.recover()
        bridge.agents()  # start listing models in the background
        await bridge.features.start()
        watcher = asyncio.create_task(watch_token(bridge)) if bridge.token_dir is not None else None
        yield
        if watcher is not None:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
        try:
            await bridge.features.stop()  # terminals and uploads, before the sessions
        except Exception:
            log.exception("file and terminal shutdown failed")
        await bridge.catalog.close()
        await bridge.manager.close_all(CLOSED_BRIDGE_SHUTDOWN)

    app = FastAPI(
        title="kumanda bridge",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/", include_in_schema=False)
    async def test_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "test.html", media_type="text/html", headers=TEST_PAGE_HEADERS)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "name": "kumanda-bridge", "version": __version__}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await ClientConnection(bridge, websocket).run()

    if tailscale is not None:
        app.add_middleware(TailscaleIdentityMiddleware, guard=tailscale)
    return app
