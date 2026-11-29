"""An agent subprocess speaking newline-delimited JSON-RPC 2.0 on stdin/stdout.

Used by the ACP (Gemini) and Codex app-server adapters. The process is put in
a Job Object (``ProcessTree``) right after it starts, so closing the session
also ends everything it spawned (Gemini's node.exe used to stay behind).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any

from ..proctree import ProcessTree

log = logging.getLogger(__name__)

LINE_LIMIT = 64 * 1024 * 1024  # one JSON message per line; tool output can be large

NotificationHandler = Callable[[str, dict[str, Any]], None]
RequestHandler = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RpcPeerError(Exception):
    """The agent answered a request with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(f"{message} ({code})")
        self.code = code
        self.message = message
        self.data = data


class PeerClosed(Exception):
    """The agent process exited or closed its output."""


class UnsupportedRequest(Exception):
    """Raised by a request handler for a server->client method we do not implement."""


class StdioRpcPeer:
    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str,
        name: str,
        on_notification: NotificationHandler,
        on_request: RequestHandler,
        env: Mapping[str, str] | None = None,
    ):
        self.argv = list(argv)
        self.cwd = cwd
        self.name = name
        self._on_notification = on_notification
        self._on_request = on_request
        self._env = dict(os.environ if env is None else env)
        self._proc: asyncio.subprocess.Process | None = None
        self._tree: ProcessTree | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._tasks: set[asyncio.Task[Any]] = set()
        self.closed: asyncio.Future[None] | None = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

    @property
    def has_job(self) -> bool:
        return bool(self._tree and self._tree.has_job)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.closed = loop.create_future()
        self._proc = await asyncio.create_subprocess_exec(
            *self.argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.cwd,
            env=self._env,
            limit=LINE_LIMIT,
        )
        self._tree = ProcessTree(self._proc.pid)
        log.info("%s started: pid=%s job=%s", self.name, self._proc.pid, self._tree.has_job)
        self._spawn(self._read_stdout())
        self._spawn(self._read_stderr())

    def _spawn(self, coro: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -------------------------------------------------------------- output

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    message = json.loads(text)
                except ValueError:
                    log.debug("%s non-JSON output: %s", self.name, text[:300])
                    continue
                if isinstance(message, dict):
                    self._dispatch(message)
        except Exception:
            log.exception("%s: reading output failed", self.name)
        finally:
            self._on_closed()

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while True:
            line = await self._proc.stderr.readline()
            if not line:
                return
            log.debug("%s stderr: %s", self.name, line.decode("utf-8", errors="replace").rstrip())

    def _on_closed(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(PeerClosed(f"{self.name} exited"))
        self._pending.clear()
        if self.closed is not None and not self.closed.done():
            self.closed.set_result(None)

    def _dispatch(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if isinstance(method, str):
            params = message.get("params")
            params = params if isinstance(params, dict) else {}
            if "id" in message and message["id"] is not None:
                self._spawn(self._serve(message["id"], method, params))
            else:
                try:
                    self._on_notification(method, params)
                except Exception:
                    log.exception("%s: handling %s failed", self.name, method)
            return
        future = self._pending.pop(message.get("id"), None)  # type: ignore[arg-type]
        if future is None or future.done():
            return
        error = message.get("error")
        if isinstance(error, dict):
            future.set_exception(RpcPeerError(int(error.get("code", -32603)), str(error.get("message", "")), error.get("data")))
        else:
            future.set_result(message.get("result"))

    async def _serve(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        try:
            result = await self._on_request(method, params)
        except UnsupportedRequest:
            self._write({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"{method} is not supported"}})
        except Exception as e:
            log.exception("%s: answering %s failed", self.name, method)
            self._write({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": str(e)}})
        else:
            self._write({"jsonrpc": "2.0", "id": request_id, "result": result})

    # --------------------------------------------------------------- input

    def _write(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            return
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        except (ConnectionError, RuntimeError) as e:
            log.debug("%s: write failed: %s", self.name, e)

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = dict(params)
        self._write(message)

    async def request(self, method: str, params: Mapping[str, Any] | None = None, timeout: float | None = None) -> Any:
        if self.closed is None or self.closed.done():
            raise PeerClosed(f"{self.name} is not running")
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": dict(params or {})})
        try:
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(request_id, None)

    # ----------------------------------------------------------- lifecycle

    async def close(self, grace: float = 3.0) -> None:
        """Close stdin, give the agent a moment, then end its whole process tree."""
        proc = self._proc
        if proc is None:
            return
        if proc.stdin is not None and not proc.stdin.is_closing():
            with suppress(Exception):
                proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), grace)
        except asyncio.TimeoutError:
            pass
        if self._tree is not None:
            self._tree.kill()  # also reaps children (e.g. node.exe, shells) that outlived the agent
        with suppress(Exception):
            await asyncio.wait_for(proc.wait(), 5)
        # Let the readers see end-of-file, then release the pipes now rather
        # than at garbage collection (possibly after the event loop is gone).
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=2)
        for task in list(self._tasks):
            task.cancel()
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            transport.close()
        self._on_closed()
