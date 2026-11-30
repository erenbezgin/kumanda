"""Codex adapter: one ``codex app-server`` process per session (stdio JSON-RPC, v2 API).

Policy (FINDINGS.md): ``approvalPolicy: untrusted`` so Codex asks before
anything but known read-only commands, and ``sandbox: danger-full-access``
because on native Windows the sandboxed modes run commands with ``C:\\`` as
the working directory (relative paths land outside the project and fail;
even ``Get-ChildItem`` lists ``C:\\``). The phone's approval is the gate,
as with Claude Code's default mode.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping
from typing import Any

from .. import __version__
from .. import schema as s
from ..errors import AgentStartError
from . import codex_convert as convert
from .rpc_session import RpcAgentSession
from .stdio_rpc import PeerClosed, RpcPeerError, UnsupportedRequest

log = logging.getLogger(__name__)

APPROVAL_POLICY = "untrusted"
SANDBOX = "danger-full-access"
NOTE_PREFIX = "Not from the user about the action they just denied: "


class CodexSession(RpcAgentSession):
    agent = "codex"

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.thread_id: str | None = None
        self.turn_id: str | None = None
        self._started: set[str] = set()
        self._file_items: dict[str, list[dict[str, Any]]] = {}
        self._turn_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._finished_turns: dict[str, dict[str, Any]] = {}
        self._said_this_turn = False

    def peer_argv(self) -> list[str]:
        return [*self.command, "app-server"]

    def peer_env(self) -> Mapping[str, str]:
        env = dict(super().peer_env() or os.environ)
        # codex.exe looks for its helpers (rg, sandbox runners) next to itself via PATH (#28278).
        exe_dir = os.path.dirname(self.command[0])
        if exe_dir:
            env["PATH"] = exe_dir + os.pathsep + env.get("PATH", "")
        return env

    async def handshake(self) -> None:
        assert self.peer is not None
        await self.peer.request("initialize", {
            "clientInfo": {"name": "kumanda-bridge", "title": "kumanda", "version": __version__},
            "capabilities": None,
        }, timeout=60)
        self.peer.notify("initialized")
        account = await self.peer.request("account/read", {}, timeout=60)
        if isinstance(account, Mapping) and account.get("account") is None and account.get("requiresOpenaiAuth"):
            raise AgentStartError("codex: giriş yapılmamış; bilgisayarda 'codex login' çalıştırın")
        try:
            params: dict[str, Any] = {"cwd": self.cwd, "approvalPolicy": APPROVAL_POLICY, "sandbox": SANDBOX}
            if self.model:
                params["model"] = self.model
            started = await self.peer.request("thread/start", params, timeout=120)
        except RpcPeerError as e:
            raise AgentStartError(f"codex: {e.message}") from e
        thread = started.get("thread") if isinstance(started, Mapping) else None
        self.thread_id = str(thread.get("id")) if isinstance(thread, Mapping) and thread.get("id") else None
        if not self.thread_id:
            raise AgentStartError("codex: thread/start returned no thread id")
        self.agent_info({"agentSessionId": self.thread_id, "model": started.get("model")})

    # --------------------------------------------------------------- turns

    async def run_turn(self, text: str) -> dict[str, Any]:
        assert self.peer is not None and self.peer.closed is not None
        self._said_this_turn = False
        try:
            params: dict[str, Any] = {
                "threadId": self.thread_id,
                "input": [{"type": "text", "text": text, "text_elements": []}],
            }
            if self.effort:  # Codex takes the reasoning effort per turn
                params["effort"] = self.effort
            started = await self.peer.request("turn/start", params)
        except RpcPeerError as e:
            return {"sessionUpdate": s.TURN_END, "status": s.STATUS_ERROR, "stopReason": None, "isError": True,
                    "errorMessage": s.truncate_text(e.message, 2000)}
        turn = started.get("turn") if isinstance(started, Mapping) else None
        self.turn_id = str(turn.get("id")) if isinstance(turn, Mapping) else None
        if not self.turn_id:
            raise RuntimeError("turn/start returned no turn id")
        finished = self._finished_turns.pop(self.turn_id, None)
        if finished is None:
            waiter = asyncio.get_running_loop().create_future()
            self._turn_waiters[self.turn_id] = waiter
            done, _ = await asyncio.wait({waiter, self.peer.closed}, return_when=asyncio.FIRST_COMPLETED)
            self._turn_waiters.pop(self.turn_id, None)
            if waiter not in done:
                raise PeerClosed("codex exited during the turn")
            finished = waiter.result()
        return convert.turn_end(finished, interrupted=self.interrupted)

    async def interrupt(self) -> None:
        if self.peer is not None and self.turn_id:
            await self.peer.request("turn/interrupt", {"threadId": self.thread_id, "turnId": self.turn_id}, timeout=10)

    # --------------------------------------------------------- from codex

    def on_notification(self, method: str, params: dict[str, Any]) -> None:
        thread_id = params.get("threadId")
        if thread_id is not None and thread_id != self.thread_id:
            return
        if method in ("item/started", "item/completed"):
            item = params.get("item")
            if not isinstance(item, Mapping):
                return
            if item.get("type") == "fileChange":
                self._file_items[str(item.get("id"))] = convert.file_changes(item.get("changes"))
            for update in convert.convert_item(method, item, self._started):
                if update["sessionUpdate"] == s.AGENT_MESSAGE_CHUNK:
                    # Codex items are whole messages, but ACP chunks are joined as they are:
                    # keep a second message of the same turn apart from the first.
                    if self._said_this_turn:
                        update["content"] = s.text_content("\n\n" + update["content"]["text"])
                    self._said_this_turn = True
                self.emit(update)
        elif method == "turn/completed":
            turn = params.get("turn")
            if not isinstance(turn, Mapping) or not turn.get("id"):
                return
            turn_id = str(turn["id"])
            waiter = self._turn_waiters.get(turn_id)
            if waiter is not None and not waiter.done():
                waiter.set_result(dict(turn))
            else:
                self._finished_turns[turn_id] = dict(turn)
        elif method == "error":
            error = params.get("error")
            message = error.get("message") if isinstance(error, Mapping) else None
            if message and not params.get("willRetry"):
                self.emit({"sessionUpdate": s.AGENT_ERROR, "message": s.truncate_text(str(message))})

    async def on_request(self, method: str, params: dict[str, Any]) -> Any:
        if method in convert.APPROVAL_METHODS:
            tool_call, extra = convert.approval_tool_call(method, params, self._file_items)
            decision = await self.ask_permission(tool_call, extra)
            response = convert.approval_response(method, params, decision.option_id, decision.note)
            if decision.option_id == s.OPTION_DENY and decision.note and method.startswith("item/"):
                asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self._steer(decision.note)))
            return response
        if method == "mcpServer/elicitation/request":
            return {"action": "decline", "content": None, "_meta": None}
        raise UnsupportedRequest(method)

    async def _steer(self, note: str) -> None:
        """Codex decisions carry no message: pass the deny note into the running turn."""
        if self.peer is None or not self.turn_id:
            return
        try:
            await self.peer.request("turn/steer", {
                "threadId": self.thread_id,
                "expectedTurnId": self.turn_id,
                "input": [{"type": "text", "text": NOTE_PREFIX + note, "text_elements": []}],
            }, timeout=10)
        except Exception as e:  # the turn may have ended already
            log.info("session %s: could not pass the deny note to codex: %s", self.session_id, e)
