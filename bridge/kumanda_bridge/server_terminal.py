"""The ``terminal/*`` methods (TASARIM.md §3.2, §5).

The handlers are thin on purpose: ``TerminalManager`` checks switch, transport
and grant. Apart from ``close`` none of them awaits, so an ``open``/``attach``
response leaves before its output and input keeps its order.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from . import schema as s
from .server_common import operation

if TYPE_CHECKING:
    from .server import ClientConnection

Handler = Callable[[dict[str, Any]], Awaitable[Any]]


def handlers(client: ClientConnection) -> dict[str, Handler]:
    features = client.bridge.features
    conn_id = client.conn.id
    manager, audit = features.terminals, features.audit

    async def challenge(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_CHALLENGE, conn_id):
            return manager.challenge(conn_id)

    async def unlock(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_UNLOCK, conn_id, log_ok=True):
            return manager.unlock(conn_id, params.get("nonce"), params.get("mac"), params.get("grant"))

    async def open_(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_OPEN, conn_id, params.get("cwd")) as op:
            op.start()  # a shell is a change: no audit row, no shell
            result = manager.open(conn_id, params.get("cwd"), params.get("cols"), params.get("rows"))
            op.path = result["cwd"]
            return result

    async def list_(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_LIST, conn_id):
            return manager.list_terminals(conn_id)

    async def attach(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_ATTACH, conn_id, log_ok=True):
            return manager.attach(conn_id, params.get("terminalId"), params.get("fromOffset"))

    async def detach(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_DETACH, conn_id):
            return manager.detach(conn_id, params.get("terminalId"))

    async def input_(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_INPUT, conn_id):
            return manager.input(
                conn_id, params.get("terminalId"), params.get("data"), params.get("auto"))

    async def resize(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_RESIZE, conn_id):
            return manager.resize(conn_id, params.get("terminalId"), params.get("cols"), params.get("rows"))

    async def ack(params: dict[str, Any]) -> Any:
        manager.ack(conn_id, params.get("terminalId"), params.get("offset"))
        return {}

    async def close(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_TERMINAL_CLOSE, conn_id, log_ok=True):
            return await manager.close(conn_id, params.get("terminalId"))

    return {
        s.M_TERMINAL_CHALLENGE: challenge,
        s.M_TERMINAL_UNLOCK: unlock,
        s.M_TERMINAL_OPEN: open_,
        s.M_TERMINAL_LIST: list_,
        s.M_TERMINAL_ATTACH: attach,
        s.M_TERMINAL_DETACH: detach,
        s.M_TERMINAL_INPUT: input_,
        s.M_TERMINAL_RESIZE: resize,
        s.M_TERMINAL_ACK: ack,
        s.M_TERMINAL_CLOSE: close,
    }
