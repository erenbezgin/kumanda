import asyncio
import sys
import time
from pathlib import Path

import pytest

from kumanda_bridge.adapters.stdio_rpc import PeerClosed, RpcPeerError, StdioRpcPeer, UnsupportedRequest
from kumanda_bridge.proctree import is_process_alive

FAKE = Path(__file__).parent / "fake_agents" / "echo_rpc.py"


def make_peer(tmp_path, on_request=None):
    notes = []

    async def default_request(method, params):
        raise UnsupportedRequest(method)

    peer = StdioRpcPeer(
        [sys.executable, str(FAKE)],
        cwd=str(tmp_path),
        name="fake",
        on_notification=lambda method, params: notes.append((method, params)),
        on_request=on_request or default_request,
    )
    return peer, notes


def test_requests_notifications_and_errors(tmp_path):
    async def run():
        peer, notes = make_peer(tmp_path)
        await peer.start()
        assert await peer.request("echo", {"a": 1}, timeout=10) == {"a": 1}
        with pytest.raises(RpcPeerError) as error:
            await peer.request("fail", timeout=10)
        assert error.value.code == -32001 and error.value.message == "nope"
        assert notes == [("hello", {"from": "fake"})]
        await peer.close()

    asyncio.run(run())


def test_agent_requests_are_answered_by_the_handler(tmp_path):
    async def answer(method, params):
        if method == "client/question":
            return {"ok": params["q"]}
        raise UnsupportedRequest(method)

    async def run():
        peer, _ = make_peer(tmp_path, answer)
        await peer.start()
        result = await peer.request("ask", {"question": "client/question"}, timeout=10)
        assert result["clientSaid"] == {"jsonrpc": "2.0", "id": "srv-1", "result": {"ok": 1}}
        result = await peer.request("ask", {"question": "client/unknown"}, timeout=10)
        assert result["clientSaid"]["error"]["code"] == -32601
        await peer.close()

    asyncio.run(run())


def test_exit_fails_pending_requests(tmp_path):
    async def run():
        peer, _ = make_peer(tmp_path)
        await peer.start()
        with pytest.raises(PeerClosed):
            await peer.request("exit", timeout=10)
        await asyncio.wait_for(peer.closed, 10)
        with pytest.raises(PeerClosed):
            await peer.request("echo")
        await peer.close()

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are Windows-only")
def test_close_ends_the_whole_process_tree(tmp_path):
    async def run():
        peer, _ = make_peer(tmp_path)
        await peer.start()
        assert peer.has_job
        child = (await peer.request("spawn_child", timeout=10))["pid"]
        assert is_process_alive(child)
        await peer.close(grace=0.5)
        return peer.pid, child

    agent, child = asyncio.run(run())
    deadline = time.monotonic() + 10
    while (is_process_alive(agent) or is_process_alive(child)) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not is_process_alive(agent)
    assert not is_process_alive(child)
