import asyncio

import pytest

from kumanda_bridge import schema as s
from kumanda_bridge.permissions import BY_CLIENT, BY_TIMEOUT, Decision, PermissionBroker
from kumanda_bridge.store import Store

TOOL_CALL = {"toolCallId": "toolu_1", "toolName": "Write", "title": "Write a.txt", "kind": "edit"}


@pytest.fixture
def harness(tmp_path):
    store = Store(tmp_path / "test.db")
    emitted, broadcast = [], []

    def emit(session_id, update):
        emitted.append((session_id, update))

    def make(timeout=5.0):
        return PermissionBroker(store, emit, broadcast.append, timeout)

    yield store, make, emitted, broadcast
    store.close()


def kinds(emitted):
    return [u["sessionUpdate"] for _, u in emitted]


def test_client_response_resolves_and_is_persisted(harness):
    store, make, emitted, broadcast = harness
    broker = make()

    async def scenario():
        task = asyncio.create_task(broker.request("sess_1", TOOL_CALL))
        await asyncio.sleep(0)
        [req] = broadcast
        assert req["method"] == "session/request_permission"
        assert [o["optionId"] for o in req["params"]["options"]] == ["allow", "deny", "deny_and_stop"]
        assert broker.pending_requests() == [req]  # what a reconnecting client gets
        assert broker.respond(req["id"], {"outcome": {"outcome": "selected", "optionId": "deny"}, "message": "hayır"})
        return await task, req["id"]

    decision, perm_id = asyncio.run(scenario())
    assert decision == Decision("deny", BY_CLIENT, "hayır")
    record = store.get_permission(perm_id)
    assert (record["status"], record["option_id"], record["decided_by"]) == ("resolved", "deny", "client")
    assert broker.pending_requests() == []
    assert kinds(emitted) == ["permission_requested", "permission_resolved"]


def test_unanswered_request_is_denied_after_timeout(harness):
    store, make, emitted, broadcast = harness
    broker = make(timeout=0.05)
    decision = asyncio.run(broker.request("sess_1", TOOL_CALL))
    assert decision == Decision(s.OPTION_DENY, BY_TIMEOUT)
    assert store.get_permission(broadcast[0]["id"])["decided_by"] == "timeout"
    assert emitted[-1][1]["decidedBy"] == "timeout"


def test_second_answer_is_ignored(harness):
    store, make, emitted, broadcast = harness
    broker = make()

    async def scenario():
        task = asyncio.create_task(broker.request("sess_1", TOOL_CALL))
        await asyncio.sleep(0)
        perm_id = broadcast[0]["id"]
        first = broker.respond(perm_id, {"outcome": {"outcome": "selected", "optionId": "allow"}})
        second = broker.respond(perm_id, {"outcome": {"outcome": "selected", "optionId": "deny"}})
        return first, second, await task

    first, second, decision = asyncio.run(scenario())
    assert (first, second, decision.option_id) == (True, False, "allow")
    assert kinds(emitted).count("permission_resolved") == 1


def test_closing_a_session_stops_its_pending_requests(harness):
    store, make, emitted, broadcast = harness
    broker = make()

    async def scenario():
        mine = asyncio.create_task(broker.request("sess_1", TOOL_CALL))
        other = asyncio.create_task(broker.request("sess_2", TOOL_CALL))
        await asyncio.sleep(0)
        assert broker.resolve_session("sess_1", "session_closed") == 1
        decision = await mine
        assert not other.done()
        other.cancel()
        return decision

    decision = asyncio.run(scenario())
    assert (decision.option_id, decision.decided_by) == ("deny_and_stop", "session_closed")


def test_stale_requests_from_a_previous_run_are_closed(harness):
    store, make, emitted, broadcast = harness
    store.create_permission("perm_old", "sess_x", "toolu_x", {"sessionId": "sess_x"}, s.utc_now(), s.utc_now())
    broker = make()
    assert broker.resolve_all_stale() == 1
    assert store.get_permission("perm_old")["decided_by"] == "bridge_restart"
