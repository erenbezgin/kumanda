"""Shared helpers for adapter tests: a real PermissionBroker on an in-memory store."""

import asyncio
import sys
from pathlib import Path

from kumanda_bridge.permissions import PermissionBroker
from kumanda_bridge.store import Store

FAKE_AGENTS = Path(__file__).parent / "fake_agents"


def fake_command(name: str) -> list[str]:
    return [sys.executable, str(FAKE_AGENTS / name)]


class Harness:
    def __init__(self, timeout_seconds: float = 30):
        self.store = Store(":memory:")
        self.updates: list[dict] = []
        self.requests: list[dict] = []
        self.broker = PermissionBroker(self.store, self._broker_emit, self.requests.append, timeout_seconds)

    def _broker_emit(self, session_id, update):
        self.updates.append(dict(update))

    def emit(self, update):
        self.updates.append(dict(update))

    def kinds(self) -> list[str]:
        return [u["sessionUpdate"] for u in self.updates]

    def of_kind(self, kind: str) -> list[dict]:
        return [u for u in self.updates if u["sessionUpdate"] == kind]

    async def next_permission(self, timeout: float = 15) -> dict:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            pending = self.store.pending_permissions()
            if pending:
                return pending[0]
            await asyncio.sleep(0.02)
        raise TimeoutError("no permission request arrived")

    async def answer(self, option_id: str, note: str | None = None) -> dict:
        record = await self.next_permission()
        result = {"outcome": {"outcome": "selected", "optionId": option_id}}
        if note:
            result["message"] = note
        assert self.broker.respond(record["id"], result)
        return record
