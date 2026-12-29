"""Approval requests: persisted, broadcast, answered by any client, by timeout, or by the rules.

Before a request reaches the phone the broker asks its ``auto`` hook (the
session's approval mode and the rule engine, see rules.py). An approved
request is recorded and resolved at once with ``decidedBy: "auto:<rule>"``
and never sent to clients; an asked one carries ``autoApproval`` with the
rule that kept it from being automatic, when a mode was on.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from . import schema as s
from .rules import ASK_MODE, Verdict
from .store import Store

log = logging.getLogger(__name__)

# decided_by values
BY_CLIENT = "client"
BY_TIMEOUT = "timeout"
BY_CANCEL = "cancel"
BY_SESSION_CLOSED = "session_closed"
BY_BRIDGE_RESTART = "bridge_restart"
BY_ABORTED = "aborted"


@dataclass(frozen=True)
class Decision:
    option_id: str
    decided_by: str
    note: str | None = None
    reason: str | None = None  # why an automatic decision was made


AutoDecider = Callable[[str, Mapping[str, Any], "Mapping[str, Any] | None"], "Verdict | None"]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class PermissionBroker:
    """Turns an agent's "may I?" into a JSON-RPC request every client sees.

    The decision is whichever comes first: a client response, the timeout
    (auto deny) or the session going away. The SQLite row is the arbiter, so a
    late second answer is ignored.
    """

    def __init__(
        self,
        store: Store,
        emit: Callable[[str, dict[str, Any]], Any],
        broadcast: Callable[[dict[str, Any]], None],
        timeout_seconds: float,
    ):
        self.store = store
        self._emit = emit
        self._broadcast = broadcast
        self.timeout_seconds = timeout_seconds
        self._waiters: dict[str, asyncio.Future[Decision]] = {}
        self.auto: AutoDecider | None = None

    def _verdict(self, session_id: str, tool_call: Mapping[str, Any], extra: Mapping[str, Any] | None) -> Verdict | None:
        if self.auto is None:
            return None
        try:
            return self.auto(session_id, tool_call, extra)
        except Exception:  # a broken rule must fail towards asking
            log.exception("auto approval check failed; asking instead")
            return None

    async def request(
        self, session_id: str, tool_call: Mapping[str, Any], extra: Mapping[str, Any] | None = None
    ) -> Decision:
        loop = asyncio.get_running_loop()
        permission_id = f"perm_{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc)
        expires_at = _iso(now + timedelta(seconds=self.timeout_seconds))
        verdict = self._verdict(session_id, tool_call, extra)
        params: dict[str, Any] = {
            "sessionId": session_id,
            "permissionId": permission_id,
            "toolCall": dict(tool_call),
            "options": [dict(o) for o in s.PERMISSION_OPTIONS],
            "expiresAt": expires_at,
            **(extra or {}),
        }
        if verdict is not None and not verdict.auto and not verdict.deny and verdict.rule != ASK_MODE:
            params["autoApproval"] = {"rule": verdict.rule, "reason": verdict.reason}
        self.store.create_permission(
            permission_id, session_id, tool_call.get("toolCallId"), params, _iso(now), expires_at
        )
        future: asyncio.Future[Decision] = loop.create_future()
        self._waiters[permission_id] = future
        self._emit(
            session_id,
            {
                "sessionUpdate": s.PERMISSION_REQUESTED,
                "permissionId": permission_id,
                "toolCall": dict(tool_call),
                "expiresAt": expires_at,
            },
        )
        if verdict is not None and (verdict.auto or verdict.deny):
            option = s.OPTION_DENY if verdict.deny else s.OPTION_ALLOW
            decision = Decision(option, verdict.decided_by, reason=verdict.reason)
            self.resolve(permission_id, decision)
            self._waiters.pop(permission_id, None)
            return decision
        self._broadcast(s.request(permission_id, s.M_REQUEST_PERMISSION, params))
        try:
            done, _ = await asyncio.wait({future}, timeout=self.timeout_seconds)
            if not done:
                self.resolve(permission_id, Decision(s.OPTION_DENY, BY_TIMEOUT))
            return future.result()
        except asyncio.CancelledError:
            self.resolve(permission_id, Decision(s.OPTION_DENY_AND_STOP, BY_ABORTED))
            raise
        finally:
            self._waiters.pop(permission_id, None)

    def resolve(self, permission_id: str, decision: Decision) -> bool:
        record = self.store.get_permission(permission_id)
        if record is None:
            return False
        if not self.store.resolve_permission(
            permission_id, decision.option_id, decision.decided_by, decision.note, s.utc_now()
        ):
            return False
        future = self._waiters.get(permission_id)
        if future is not None and not future.done():
            future.set_result(decision)
        update: dict[str, Any] = {
            "sessionUpdate": s.PERMISSION_RESOLVED,
            "permissionId": permission_id,
            "toolCallId": record["tool_call_id"],
            "optionId": decision.option_id,
            "decidedBy": decision.decided_by,
        }
        if decision.note:
            update["note"] = decision.note
        if decision.reason:
            update["reason"] = decision.reason
        self._emit(record["session_id"], update)
        log.info("permission %s -> %s (%s)", permission_id, decision.option_id, decision.decided_by)
        return True

    def respond(self, permission_id: str, result: object) -> bool:
        """Apply a client's JSON-RPC result. Raises ValueError on a malformed outcome."""
        option_id, note = s.parse_permission_outcome(result)
        return self.resolve(permission_id, Decision(option_id, BY_CLIENT, note))

    def resolve_session(self, session_id: str, decided_by: str, option_id: str = s.OPTION_DENY_AND_STOP) -> int:
        count = 0
        for record in self.store.pending_permissions(session_id):
            if self.resolve(record["id"], Decision(option_id, decided_by)):
                count += 1
        return count

    def reevaluate(self, session_id: str) -> int:
        """After a mode change: approve the session's pending requests the rules now allow."""
        count = 0
        for record in self.store.pending_permissions(session_id):
            request = record["request"]
            verdict = self._verdict(session_id, request.get("toolCall") or {}, request)
            if verdict is not None and verdict.auto:
                decision = Decision(s.OPTION_ALLOW, verdict.decided_by, reason=verdict.reason)
                if self.resolve(record["id"], decision):
                    count += 1
        return count

    def resolve_all_stale(self) -> int:
        """At startup: requests left pending by a previous run can never be answered."""
        count = 0
        for record in self.store.pending_permissions():
            if self.resolve(record["id"], Decision(s.OPTION_DENY_AND_STOP, BY_BRIDGE_RESTART)):
                count += 1
        return count

    def pending_requests(self) -> list[dict[str, Any]]:
        """Live ``session/request_permission`` requests to re-send on reconnect."""
        return [
            s.request(r["id"], s.M_REQUEST_PERMISSION, r["request"])
            for r in self.store.pending_permissions()
        ]
