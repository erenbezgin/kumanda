"""The sender of one connection."""

import asyncio
import json

from kumanda_bridge.hub import Connection


class Socket:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        text.encode("utf-8")  # what a real WebSocket does
        self.sent.append(json.loads(text))


def test_a_name_with_a_lone_surrogate_does_not_stop_the_connection():
    """NTFS allows such names, so files/list can return one."""
    async def run():
        socket = Socket()
        conn = Connection(socket)
        for message in ({"name": "a\ud800.txt"}, {"name": "ağ.txt"}):
            conn.send(message)
        sender = asyncio.create_task(conn.run_sender())
        while not conn.queue.empty():
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        conn.stop()
        await sender
        assert socket.sent == [{"name": "a\ud800.txt"}, {"name": "ağ.txt"}]

    asyncio.run(asyncio.wait_for(run(), 5))
