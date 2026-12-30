"""Claude Code adapter: one CLI process per session, driven by claude-agent-sdk.

ClaudeSDKClient must be connected, used and disconnected inside one async
context, so every session owns a single runner task that does all three and
takes prompts from a queue. Other tasks only queue work, resolve approvals or
send an interrupt (a control message, safe from any task).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, SystemMessage
from claude_agent_sdk.types import ToolPermissionContext

from .. import schema as s
from ..errors import SessionBusy, SessionClosed
from ..permissions import BY_CANCEL, BY_SESSION_CLOSED, PermissionBroker
from ..proctree import ProcessTree
from .claude_convert import (
    convert_message,
    permission_extra,
    permission_tool_call,
    to_sdk_permission_result,
    turn_end_update,
)

log = logging.getLogger(__name__)

_CLOSE = object()
SPAWN_POLL_SECONDS = 0.01
SPAWN_WATCH_SECONDS = 120.0
INTERRUPT_TIMEOUT_SECONDS = 10.0
CLOSE_GRACE_SECONDS = 30.0


def _cli_pid(client: ClaudeSDKClient) -> int | None:
    # The SDK does not expose the CLI pid; read it from the default transport.
    transport = getattr(client, "_transport", None)
    process = getattr(transport, "_process", None)
    pid = getattr(process, "pid", None)
    return pid if isinstance(pid, int) else None


def _ended(status: str, message: str) -> dict[str, Any]:
    return {
        "sessionUpdate": s.TURN_END,
        "status": status,
        "stopReason": None,
        "isError": status == s.STATUS_ERROR,
        "errorMessage": message,
    }


class ClaudeSession:
    agent = "claude"

    def __init__(
        self,
        *,
        session_id: str,
        cwd: str,
        cli_path: str | None,
        setting_sources: Sequence[str],
        permission_mode: str,
        broker: PermissionBroker,
        emit: Callable[[dict[str, Any]], Any],
        on_agent_info: Callable[[Mapping[str, Any]], None] | None = None,
        model: str | None = None,
        effort: str | None = None,
        resume: str | None = None,
    ):
        self.session_id = session_id
        self.model = model  # None: the CLI's own default
        self.effort = effort
        self.resume = resume  # a conversation on this PC to go on from
        self.cwd = cwd
        self.cli_path = cli_path
        self.setting_sources = list(setting_sources)
        self.permission_mode = permission_mode
        self._broker = broker
        self._emit = emit
        self._on_agent_info = on_agent_info
        self._commands: asyncio.Queue[Any] = asyncio.Queue()
        self._ready: asyncio.Future[None] | None = None
        self._client: ClaudeSDKClient | None = None
        self._tree: ProcessTree | None = None
        self._interrupted = False
        self.task: asyncio.Task[None] | None = None
        self.busy = False
        self.closing = False
        self.closed = False

    @property
    def cli_pid(self) -> int | None:
        return self._tree.pid if self._tree else None

    # ----------------------------------------------------------- lifecycle

    async def start(self) -> None:
        self._ready = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self._run(), name=f"claude-{self.session_id}")
        await asyncio.shield(self._ready)

    def _options(self) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=self.cwd,
            cli_path=self.cli_path,
            permission_mode=self.permission_mode,  # type: ignore[arg-type]
            can_use_tool=self._can_use_tool,
            setting_sources=self.setting_sources,  # type: ignore[arg-type]
            system_prompt={"type": "preset", "preset": "claude_code"},
            stderr=self._on_stderr,
            model=self.model,
            effort=self.effort,  # type: ignore[arg-type]
            resume=self.resume,
            fork_session=self.resume is not None,  # the original stays as it is, someone may be using it
        )

    async def _watch_spawn(self, client: ClaudeSDKClient) -> None:
        """Put the CLI into a job object as soon as it exists (during connect)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SPAWN_WATCH_SECONDS
        while loop.time() < deadline:
            pid = _cli_pid(client)
            if pid is not None:
                self._tree = ProcessTree(pid)
                log.info("session %s: claude pid=%s job=%s", self.session_id, pid, self._tree.has_job)
                return
            await asyncio.sleep(SPAWN_POLL_SECONDS)

    async def _run(self) -> None:
        assert self._ready is not None
        client = ClaudeSDKClient(options=self._options())
        watcher = asyncio.create_task(self._watch_spawn(client))
        try:
            await client.connect()
            self._client = client
            self._ready.set_result(None)
            while True:
                command = await self._commands.get()
                if command is _CLOSE:
                    break
                text, future = command
                try:
                    end = await self._run_turn(client, text)
                except Exception as e:  # CLI died or the protocol broke: end the session
                    log.exception("session %s: turn failed", self.session_id)
                    end = _ended(s.STATUS_ERROR, f"{type(e).__name__}: {e}")
                    self._emit(end)
                    self._finish(future, end)
                    break
                self._finish(future, end)
        except Exception as e:
            if not self._ready.done():
                self._ready.set_exception(e)
            else:
                log.exception("session %s crashed", self.session_id)
                self._emit({"sessionUpdate": s.AGENT_ERROR, "message": f"session crashed: {e}"})
        finally:
            watcher.cancel()
            self._client = None
            if self._tree is not None and not self._tree.has_job:
                self._tree.kill()  # taskkill /T needs the root alive, so go first
            with suppress(Exception):
                await client.disconnect()
            if self._tree is not None:
                self._tree.kill()  # job: also reaps orphans left by disconnect
            self.closed = True
            self.busy = False
            while not self._commands.empty():
                command = self._commands.get_nowait()
                if command is not _CLOSE:
                    self._finish(command[1], _ended(s.STATUS_ERROR, "session closed"))
            if not self._ready.done():
                self._ready.set_exception(SessionClosed("session ended before it was ready"))

    def _finish(self, future: asyncio.Future[dict[str, Any]], end: dict[str, Any]) -> None:
        self.busy = False  # before resolving: the manager may accept a new prompt
        if not future.done():
            future.set_result(end)

    async def _run_turn(self, client: ClaudeSDKClient, text: str) -> dict[str, Any]:
        self._interrupted = False
        await client.query(text)
        async for message in client.receive_response():
            if isinstance(message, SystemMessage) and message.subtype == "init":
                self._agent_info(message.data)
            for update in convert_message(message):
                self._emit(update)
            if isinstance(message, ResultMessage):
                end = turn_end_update(message, interrupted=self._interrupted)
                self._emit(end)
                return end
        raise RuntimeError("Claude output ended without a result message")

    def _agent_info(self, data: Mapping[str, Any]) -> None:
        if self._on_agent_info is not None:
            self._on_agent_info({"agentSessionId": data.get("session_id"), "model": data.get("model")})

    def _on_stderr(self, line: str) -> None:
        log.debug("session %s claude stderr: %s", self.session_id, line)

    # ------------------------------------------------------------ control

    def submit_prompt(self, text: str) -> asyncio.Future[dict[str, Any]]:
        if self.closed or self.closing:
            raise SessionClosed(self.session_id)
        if self.busy:
            raise SessionBusy(self.session_id)
        self.busy = True
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._commands.put_nowait((text, future))
        return future

    async def _interrupt(self) -> None:
        client = self._client
        if client is None:
            return
        try:
            await asyncio.wait_for(client.interrupt(), INTERRUPT_TIMEOUT_SECONDS)
        except Exception as e:
            log.warning("session %s: interrupt failed: %s", self.session_id, e)

    async def cancel(self) -> bool:
        """ACP session/cancel: stop the running turn."""
        if not self.busy or self._client is None:
            return False
        self._interrupted = True
        # A pending approval answered with deny_and_stop already interrupts the turn.
        if self._broker.resolve_session(self.session_id, BY_CANCEL) == 0:
            await self._interrupt()
        return True

    async def close(self) -> None:
        if self.task is None or self.closed:
            self.closed = True
            return
        if not self.closing:
            self.closing = True
            self._broker.resolve_session(self.session_id, BY_SESSION_CLOSED)
            if self.busy:
                self._interrupted = True
                await self._interrupt()
            self._commands.put_nowait(_CLOSE)
        done, _ = await asyncio.wait({self.task}, timeout=CLOSE_GRACE_SECONDS)
        if not done:
            log.warning("session %s did not stop in time; killing its process tree", self.session_id)
            if self._tree is not None:
                self._tree.kill()
            done, _ = await asyncio.wait({self.task}, timeout=10)
            if not done:
                self.task.cancel()

    # ---------------------------------------------------------- approvals

    async def _can_use_tool(
        self, tool_name: str, tool_input: dict[str, Any], context: ToolPermissionContext
    ) -> Any:
        tool_call = permission_tool_call(tool_name, tool_input, context)
        decision = await self._broker.request(self.session_id, tool_call, permission_extra(context))
        if decision.option_id == s.OPTION_DENY_AND_STOP:
            self._interrupted = True
        return to_sdk_permission_result(
            decision.option_id, tool_input, note=decision.note, decided_by=decision.decided_by
        )
