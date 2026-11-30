"""The bridge's uvicorn settings, against a real server on a loopback port."""

import http.client
import threading
import time

import uvicorn

from kumanda_bridge import __main__ as cli
from kumanda_bridge.identity import TailscaleGuard, TailscaleIdentityMiddleware


async def ok_app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            else:
                await send({"type": "lifespan.shutdown.complete"})
                return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_tailscale_check_sees_the_real_tcp_peer_despite_x_forwarded_for():
    """tailscale serve sends X-Forwarded-For; uvicorn must not swap the client address for it."""
    sock = cli.bind("127.0.0.1", 0)
    port = sock.getsockname()[1]
    seen = []

    def peer_check(client_port, server_port):
        seen.append((client_port, server_port))
        return None

    guard = TailscaleGuard.create(port, ["ben@gmail.com"], peer_check)
    server = uvicorn.Server(cli.server_config(TailscaleIdentityMiddleware(ok_app, guard), "127.0.0.1", port, "error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.connect()
        client_port = conn.sock.getsockname()[1]
        conn.request("GET", "/healthz", headers={"Tailscale-User-Login": "ben@gmail.com",
                                                  "X-Forwarded-For": "100.115.130.31"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
    assert seen == [(client_port, port)]
