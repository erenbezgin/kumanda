"""Authenticated WebSocket connections and fan-out of server messages."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import suppress
from typing import Any

log = logging.getLogger(__name__)

CLOSE_TOO_SLOW = 1013  # "try again later"


def _encode(message: dict[str, Any]) -> str:
    text = json.dumps(message, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # half a surrogate pair, e.g. in an NTFS file name: escape it
        return json.dumps(message)
    return text


class Connection:
    """One client. Messages are queued so a slow phone never blocks the agent."""

    def __init__(self, websocket: Any, *, max_queue: int = 2000):
        self.id = uuid.uuid4().hex[:8]
        self.websocket = websocket
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=max_queue)
        self.open = True
        self._overflowed = False

    def send(self, message: dict[str, Any]) -> None:
        if not self.open:
            return
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            log.warning("connection %s is not keeping up; closing it", self.id)
            self._overflowed = True
            self.stop()

    def stop(self) -> None:
        """Stop sending; the sender task drains and exits."""
        self.open = False
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(None)

    async def run_sender(self) -> None:
        try:
            while True:
                message = await self.queue.get()
                if message is None:
                    break
                await self.websocket.send_text(_encode(message))
        except Exception as e:  # the socket went away under us
            log.debug("connection %s sender stopped: %s", self.id, e)
        finally:
            self.open = False
            if self._overflowed:
                with suppress(Exception):
                    await self.websocket.close(code=CLOSE_TOO_SLOW)


class Hub:
    def __init__(self) -> None:
        self._connections: set[Connection] = set()

    def add(self, connection: Connection) -> None:
        self._connections.add(connection)

    def remove(self, connection: Connection) -> None:
        self._connections.discard(connection)

    async def close_all(self, code: int, reason: str) -> int:
        """Disconnect every client (e.g. after the token changed); returns how many."""
        connections = list(self._connections)
        self._connections.clear()
        for connection in connections:
            connection.stop()
            with suppress(Exception):
                await connection.websocket.close(code=code, reason=reason)
        return len(connections)

    def broadcast(self, message: dict[str, Any]) -> None:
        for connection in list(self._connections):
            connection.send(message)

    def __len__(self) -> int:
        return len(self._connections)
