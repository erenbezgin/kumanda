"""Session lifecycle shared by agents that run as a JSON-RPC subprocess (Gemini, Codex).

Subclasses implement the handshake, one prompt turn, the interrupt, and the
conversion of the agent's messages. This class gives the SessionManager the
same interface as the Claude adapter (start, submit_prompt, cancel, close,
task, busy/closing/closed) and turns every failure into a ``turn_end``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any

from .. import schema as s
from ..errors import SessionBusy, SessionClosed
from ..permissions import BY_CANCEL, BY_SESSION_CLOSED, PermissionBroker
from .stdio_rpc import StdioRpcPeer

log = logging.getLogger(__name__)

INTERRUPT_TIMEOUT_SECONDS = 10.0
START_TIMEOUT_SECONDS = 120.0


def ended(status: str, message: str | None = None, stop_reason: str | None = None,
          duration_ms: int | None = None) -> dict[str, Any]:
    update: dict[str, Any] = {
        "sessionUpdate": s.TURN_END,
        "status": status,
        "stopReason": stop_reason,
        "isError": status == s.STATUS_ERROR,
        "durationMs": duration_ms,
    }
    if message:
        update["errorMessage"] = s.truncate_text(message, 2000)
    return update


class RpcAgentSession:
    agent = "agent"

    def __init__(
        self,
        *,
        session_id: str,
        cwd: str,
        command: Sequence[str],
        broker: PermissionBroker,
        emit: Callable[[dict[str, Any]], Any],
        on_agent_info: Callable[[Mapping[str, Any]], None] | None = None,
        env: Mapping[str, str] | None = None,
        model: str | None = None,
        effort: str | None = None,
    ):
        self.session_id = session_id
        self.model = model  # None: the agent's own default
        self.effort = effort
        self.cwd = cwd
        self.command = list(command)
        self._broker = broker
        self._emit = emit
        self._on_agent_info = on_agent_info
        self._env = env
        self.peer: StdioRpcPeer | None = None
        self.task: asyncio.Task[None] | None = None
        self.busy = False
        self.closing = False
        self.closed = False
        self.interrupted = False
        self._prompt_future: asyncio.Future[dict[str, Any]] | None = None
        self._turn_task: asyncio.Task[None] | None = None

    # ------------------------------------------------- subclass interface

    def peer_argv(self) -> list[str]:
        return self.command

    def peer_env(self) -> Mapping[str, str] | None:
        return self._env

    async def handshake(self) -> None:
        raise NotImplementedError

    async def run_turn(self, text: str) -> dict[str, Any]:
        """Run one prompt turn and return its ``turn_end`` update (not yet emitted)."""
        raise NotImplementedError

    async def interrupt(self) -> None:
        raise NotImplementedError

    def on_notification(self, method: str, params: dict[str, Any]) -> None:
        raise NotImplementedError

    async def on_request(self, method: str, params: dict[str, Any]) -> Any:
        raise NotImplementedError

    # ------------------------------------------------------------ helpers

    def emit(self, update: dict[str, Any]) -> None:
        self._emit(update)

    def agent_info(self, info: Mapping[str, Any]) -> None:
        if self._on_agent_info is not None:
            self._on_agent_info(info)

    async def ask_permission(self, tool_call: Mapping[str, Any], extra: Mapping[str, Any] | None = None):
        decision = await self._broker.request(self.session_id, tool_call, extra)
        if decision.option_id == s.OPTION_DENY_AND_STOP:
            self.interrupted = True
        return decision

    # ---------------------------------------------------------- lifecycle

    async def start(self) -> None:
        self.peer = StdioRpcPeer(
            self.peer_argv(),
            cwd=self.cwd,
            name=f"{self.agent} {self.session_id[:13]}",
            on_notification=self.on_notification,
            on_request=self.on_request,
            env=self.peer_env(),
        )
        try:
            await self.peer.start()
            await asyncio.wait_for(self.handshake(), START_TIMEOUT_SECONDS)
        except BaseException:
            await self.peer.close(grace=0.5)
            raise
        self.task = asyncio.create_task(self._watch(), name=f"{self.agent}-{self.session_id}")

    async def _watch(self) -> None:
        assert self.peer is not None and self.peer.closed is not None
        await self.peer.closed
        if not self.closing:
            log.warning("session %s: %s exited", self.session_id, self.agent)
        self._finish_pending("agent exited")
        self.closed = True
        self.busy = False

    def _finish_pending(self, message: str) -> None:
        future = self._prompt_future
        if future is not None and not future.done():
            end = ended(s.STATUS_ERROR, message)
            self._emit(end)
            future.set_result(end)

    def submit_prompt(self, text: str) -> asyncio.Future[dict[str, Any]]:
        if self.closed or self.closing:
            raise SessionClosed(self.session_id)
        if self.busy:
            raise SessionBusy(self.session_id)
        self.busy = True
        self.interrupted = False
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._prompt_future = future
        self._turn_task = asyncio.create_task(self._turn(text, future))
        return future

    async def _turn(self, text: str, future: asyncio.Future[dict[str, Any]]) -> None:
        try:
            end = await self.run_turn(text)
        except asyncio.CancelledError:
            end = ended(s.STATUS_CANCELLED_BY_USER, stop_reason="cancelled")
        except Exception as e:
            log.warning("session %s: turn failed: %s", self.session_id, e)
            end = ended(s.STATUS_ERROR, f"{type(e).__name__}: {e}")
        self.busy = False  # before resolving: the manager may accept a new prompt
        if not future.done():
            self._emit(end)
            future.set_result(end)

    async def cancel(self) -> bool:
        if not self.busy:
            return False
        self.interrupted = True
        if self._broker.resolve_session(self.session_id, BY_CANCEL) == 0:
            with suppress(Exception):
                await asyncio.wait_for(self.interrupt(), INTERRUPT_TIMEOUT_SECONDS)
        return True

    async def close(self) -> None:
        if self.closed and self.peer is None:
            return
        self.closing = True
        self._broker.resolve_session(self.session_id, BY_SESSION_CLOSED)
        if self.busy:
            self.interrupted = True
            with suppress(Exception):
                await asyncio.wait_for(self.interrupt(), INTERRUPT_TIMEOUT_SECONDS)
        if self._turn_task is not None and not self._turn_task.done():
            self._turn_task.cancel()
            with suppress(BaseException):
                await self._turn_task
        if self.peer is not None:
            await self.peer.close()
        if self.task is not None:
            with suppress(BaseException):
                await asyncio.wait_for(self.task, 5)
        self._finish_pending("session closed")
        self.closed = True
        self.busy = False
