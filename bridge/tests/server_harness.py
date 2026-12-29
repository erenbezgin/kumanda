"""A bridge app with real switches, store and file layer, a fake PTY and a fake file writer."""

import base64
import contextlib
import hashlib
import time

from starlette.testclient import TestClient

from kumanda_bridge import files, switches
from kumanda_bridge.config import Config
from kumanda_bridge.hub import Hub
from kumanda_bridge.server import Bridge, create_app
from kumanda_bridge.sessions import SessionManager
from kumanda_bridge.store import Store
from kumanda_bridge.termauth import proof

from test_server import TOKEN, FakeSession, Peer
from test_terminal import FakePty, FakeTree

LOOPBACK = ("127.0.0.1", 50000)
LAN = ("192.168.1.20", 50000)


class FakeUploads:
    """Stands in for files.Uploads: records calls, keeps nothing on disk."""

    def __init__(self, ctx, staging_dir):
        self.ctx, self.staging_dir = ctx, staging_dir
        self.calls: list[tuple] = []
        self.open: dict[str, str] = {}  # uploadId -> connection

    def begin(self, conn_id, path, size, base_version):
        upload_id = f"up{len(self.calls)}"
        self.calls.append(("begin", path))
        self.open[upload_id] = conn_id
        return {"uploadId": upload_id, "chunkBytes": 262144}

    def _own(self, conn_id, upload_id):
        if self.open.get(upload_id) != conn_id:
            raise files.FileNotFound()

    def chunk(self, conn_id, upload_id, offset, data_base64):
        self._own(conn_id, upload_id)
        self.calls.append(("chunk", upload_id))
        return {"received": offset + len(base64.b64decode(data_base64))}

    def commit(self, conn_id, upload_id, sha256):
        self._own(conn_id, upload_id)
        self.calls.append(("commit", upload_id))
        del self.open[upload_id]
        return {"path": "C:\\x\\up.bin", "size": 3, "version": "h:abc"}

    def abort(self, conn_id, upload_id):
        self.calls.append(("abort", upload_id))
        self.open.pop(upload_id, None)

    def drop_connection(self, conn_id):
        self.calls.append(("drop_connection", conn_id))
        self.open = {u: c for u, c in self.open.items() if c != conn_id}

    def drop_all(self):
        self.calls.append(("drop_all",))
        self.open.clear()


class FakeWriter:
    def __init__(self):
        self.calls: list[tuple] = []

    def write_text(self, ctx, path, text, encoding, eol, base_version):
        self.calls.append(("write_text", path, text, encoding, eol, base_version))
        data = text.encode("utf-8")
        return {"path": path, "size": len(data), "version": "h:" + hashlib.sha256(data).hexdigest()}

    def create_folder(self, ctx, path):
        self.calls.append(("create_folder", path))
        return {"path": path}

    def delete(self, ctx, path, version, items):
        self.calls.append(("delete", path, version, items))
        return {"recycled": True}


class Harness:
    def __init__(self, tmp_path, monkeypatch, *, elevated=False, fake_pty=True, fake_writer=True):
        self.root = tmp_path / "projects"
        self.root.mkdir()
        self.data = tmp_path / ".data"
        self.data.mkdir()
        self.writer = FakeWriter()
        if fake_writer:
            for name in ("write_text", "create_folder", "delete"):
                monkeypatch.setattr(files, name, getattr(self.writer, name))
            monkeypatch.setattr(files, "Uploads", FakeUploads)
        self.ptys: list[FakePty] = []
        self.trees: list[FakeTree] = []
        config = Config(allowed_roots=(str(self.root),), data_dir=self.data)
        self.store = Store(tmp_path / "kumanda.db")
        hub = Hub()
        manager = SessionManager(config=config, store=self.store, hub=hub, cli_path=None, session_factory=FakeSession)
        options = {"spawn": self._spawn, "tree": self._tree, "terminate": lambda pid: None} if fake_pty else {}
        self.bridge = Bridge(config=config, token=TOKEN, store=self.store, hub=hub, manager=manager,
                             elevated=elevated, terminal_options=options)
        self.app = create_app(self.bridge)

    def _spawn(self, argv, cwd, cols, rows):
        self.ptys.append(FakePty(4000 + len(self.ptys), argv, cwd, cols, rows))
        return self.ptys[-1]

    def _tree(self, pid):
        self.trees.append(FakeTree(self.ptys[-1]))
        return self.trees[-1]

    @property
    def features(self):
        return self.bridge.features

    def switch(self, *, write=False, terminal=False):
        switches.save(self.data, switches.Switches(files_write=write, terminal=terminal))

    def key(self) -> bytes:
        text, _ = switches.load_or_create_terminal_key(self.data)
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    @contextlib.contextmanager
    def client(self, peer=LOOPBACK):
        with TestClient(self.app, client=peer) as client:
            yield client

    def audit(self, action=None):
        rows = self.store.list_audit(1000)
        return [r for r in rows if action is None or r["action"] == action]


class Caller(Peer):
    """``Peer`` with numbered requests that return the whole response."""

    def __init__(self, ws):
        super().__init__(ws)
        self.next_id = 0
        self.notifications: list[dict] = []

    def recv_until(self, predicate, limit=2000):
        def keep(message):
            if "id" not in message:
                self.notifications.append(message)
            return predicate(message)

        return super().recv_until(keep, limit)

    def call(self, method, **params):
        self.next_id += 1
        self.rpc(self.next_id, method, **params)
        return self.response(self.next_id)

    def ok(self, method, **params):
        answer = self.call(method, **params)
        assert "result" in answer, answer
        return answer["result"]

    def error(self, method, **params):
        answer = self.call(method, **params)
        assert "error" in answer, answer
        return answer["error"]

    def notified(self, method):
        for message in self.notifications:
            if message.get("method") == method:
                return message["params"]
        return self.recv_until(lambda m: m.get("method") == method)["params"]

    def unlock(self, key):
        nonce = self.ok("terminal/challenge")["nonce"]
        return self.ok("terminal/unlock", nonce=nonce, mac=proof(key, nonce))["grant"]


@contextlib.contextmanager
def connected(client):
    with client.websocket_connect("/ws") as ws:
        caller = Caller(ws)
        caller.features = caller.initialize()["features"]
        yield caller


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)
