"""TerminalManager with a fake PTY and fake transport."""

import asyncio
import logging
import queue
import threading
import time

import pytest

from kumanda_bridge import terminal as terminal_module
from kumanda_bridge.config import PathNotAllowed
from kumanda_bridge.hub import Connection
from kumanda_bridge.termauth import TerminalAuth, TerminalDisabled, TerminalLocked, proof
from kumanda_bridge.terminal import (
    CHUNK_BYTES,
    MAX_INPUT_BYTES,
    MAX_PENDING_INPUT_BYTES,
    MAX_QUEUED_MESSAGES,
    UNUSED_SECONDS,
    WINDOW_BYTES,
    InvalidTerminalParams,
    RingBuffer,
    TerminalFailed,
    TerminalManager,
    TerminalNotFound,
    shell_path,
)

KEY = bytes(range(32))
IDLE = 600


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class FakePty:
    def __init__(self, pid, argv, cwd, cols, rows):
        self.pid = pid
        self.argv, self.cwd, self.size = list(argv), cwd, (cols, rows)
        self.output = queue.Queue()
        self.written = []
        self.gate = threading.Event()  # cleared: the program is not reading
        self.gate.set()
        self.alive = True
        self.status = None
        self.closed = threading.Event()

    def feed(self, text):
        self.output.put(text)

    def exit(self, status=0):
        if self.alive:
            self.alive, self.status = False, status
            self.gate.set()
            self.output.put(None)

    def read(self):
        text = self.output.get()
        if text is None:
            raise EOFError
        return text

    def write(self, data):
        self.gate.wait(10)
        self.written.append(data)

    def set_size(self, cols, rows):
        self.size = (cols, rows)

    def isalive(self):
        return self.alive

    def get_exitstatus(self):
        return self.status

    def close(self):
        self.closed.set()


class FakeTree:
    def __init__(self, pty, has_job=True):
        self.pty, self.has_job, self.kills = pty, has_job, 0

    def kill(self):
        self.kills += 1
        self.pty.exit(1)


class Harness:
    def __init__(self, root, *, has_job=True, elevated=False, **options):
        self.root = str(root)
        self.clock = Clock()
        self.on = True
        self.has_job = has_job
        self.ptys, self.trees, self.messages, self.terminated = [], [], [], []
        self.queued = {}
        self.auth = TerminalAuth(lambda: KEY, IDLE, clock=self.clock)
        self.manager = TerminalManager(
            self.auth,
            enabled=lambda: self.on,
            roots=[self.root],
            send=lambda conn, method, params: self.messages.append((conn, method, params)),
            queued=lambda conn: self.queued.get(conn, 0),
            spawn=self.spawn,
            tree=self.tree,
            terminate=self.terminated.append,
            elevated=elevated,
            clock=self.clock,
            **options,
        )

    def spawn(self, argv, cwd, cols, rows):
        pty = FakePty(4000 + len(self.ptys), argv, cwd, cols, rows)
        self.ptys.append(pty)
        return pty

    def tree(self, pid):
        self.trees.append(FakeTree(self.ptys[-1], self.has_job))
        return self.trees[-1]

    def unlock(self, conn="a", peer="127.0.0.1"):
        self.manager.connect(conn, peer)
        nonce = self.manager.challenge(conn)["nonce"]
        return self.manager.unlock(conn, nonce, proof(KEY, nonce))["grant"]

    def open(self, conn="a"):
        if conn not in self.manager._grants:
            self.unlock(conn)
        return self.manager.open(conn, self.root, 80, 24)["terminalId"]

    def of(self, method, conn=None):
        return [p for c, m, p in self.messages if m == method and (conn is None or c == conn)]

    def output(self, conn="a"):
        return "".join(p["data"] for p in self.of("terminal/output", conn))

    def end(self, terminal_id):
        return self.manager._tabs[terminal_id].ring.end


async def until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.005)


async def settle():
    await asyncio.sleep(0.05)


def run(scenario, root, **options):
    async def main():
        h = Harness(root, **options)
        try:
            await scenario(h)
        finally:
            await h.manager.close_all("shutdown")

    asyncio.run(main())


def locked(reason, call, *args):
    with pytest.raises(TerminalLocked) as caught:
        call(*args)
    assert caught.value.reason == reason


# ------------------------------------------------------------------- ring buffer


def test_ring_keeps_offsets_and_reports_what_is_gone():
    ring = RingBuffer(8)
    ring.append(b"abcdef")
    assert (ring.start, ring.end) == (0, 6)
    ring.append(b"ghij")
    assert (ring.start, ring.end) == (2, 10)
    chunk = ring.read(0, 100)
    assert (chunk.offset, chunk.end, chunk.data, chunk.gap) == (2, 10, b"cdefghij", 2)
    assert ring.read(5, 3).data == b"fgh"
    assert ring.read(10, 100).data == b"" and ring.read(99, 100).offset == 10


def test_multibyte_never_split():
    text = "aş中😀" * 50
    ring = RingBuffer(101)
    for character in text:
        ring.append(character.encode())
    data = text.encode()
    assert ring.end == len(data) and ring.end - ring.start <= 101
    for limit in (4, 5, 7, 16):
        offset, seen = ring.start, ""
        while offset < ring.end:
            chunk = ring.read(offset, limit)
            assert chunk.data and len(chunk.data) <= limit and chunk.gap == 0
            seen += chunk.data.decode()  # raises on a split character
            offset = chunk.end
        assert seen == data[ring.start:].decode()
    for offset in range(ring.start, ring.end):  # even an offset inside a character
        ring.read(offset, 8).data.decode()


# ------------------------------------------------------------- input and output


def test_open_input_output(tmp_path):
    async def scenario(h):
        h.unlock()
        result = h.manager.open("a", h.root, 100, 30)
        tid = result["terminalId"]
        assert result["shell"] == "powershell" and (result["cols"], result["rows"]) == (100, 30)
        pty = h.ptys[0]
        assert pty.argv == [shell_path("powershell"), "-NoLogo"] and pty.size == (100, 30)
        assert h.messages == []  # nothing before the caller has sent its response
        pty.feed("PS> ")
        pty.feed("merhaba şğ\r\n")
        await until(lambda: h.output().endswith("\r\n"))
        outputs = h.of("terminal/output")
        assert h.output() == "PS> merhaba şğ\r\n"
        assert outputs[0]["offset"] == 0 and outputs[-1]["end"] == len(h.output().encode())
        assert all(p["gap"] == 0 and p["terminalId"] == tid for p in outputs)
        h.manager.input("a", tid, "dir\r")
        await until(lambda: pty.written == ["dir\r"])
        h.manager.resize("a", tid, 120, 40)
        assert pty.size == (120, 40)
        [listed] = h.manager.list_terminals("a")["terminals"]
        assert listed["state"] == "running" and listed["end"] == h.end(tid) and listed["createdAt"].endswith("Z")

    run(scenario, tmp_path)


def test_input_keeps_order(tmp_path):
    async def scenario(h):
        tid = h.open()
        h.ptys[0].gate.clear()
        for i in range(200):
            h.manager.input("a", tid, f"{i};")  # queued before returning, even while blocked
        h.ptys[0].gate.set()
        await until(lambda: len(h.ptys[0].written) == 200)
        assert h.ptys[0].written == [f"{i};" for i in range(200)]

    run(scenario, tmp_path)


def test_input_limits(tmp_path):
    async def scenario(h):
        tid = h.open()
        for bad in (None, 5, "x" * (MAX_INPUT_BYTES + 1), "ş" * (MAX_INPUT_BYTES // 2 + 1), "\ud800"):
            with pytest.raises(InvalidTerminalParams):
                h.manager.input("a", tid, bad)
        h.ptys[0].gate.clear()
        block = "x" * MAX_INPUT_BYTES
        for _ in range(MAX_PENDING_INPUT_BYTES // MAX_INPUT_BYTES):
            h.manager.input("a", tid, block)
        with pytest.raises(TerminalFailed) as caught:
            h.manager.input("a", tid, "y")
        assert caught.value.reason == "input_full"
        h.ptys[0].gate.set()
        await until(lambda: h.manager._tabs[tid].write_bytes == 0)
        h.manager.input("a", tid, "y")

    run(scenario, tmp_path)


def test_window_waits_for_acks(tmp_path):
    async def scenario(h):
        tid = h.open()
        for _ in range(100):
            h.ptys[0].feed("x" * 4096)
        await until(lambda: h.end(tid) == 409600)
        await settle()
        assert len(h.output()) == WINDOW_BYTES
        assert max(len(p["data"]) for p in h.of("terminal/output")) <= CHUNK_BYTES
        h.manager.ack("b", tid, WINDOW_BYTES)  # not the attached connection
        h.manager.ack("a", tid, "all")
        await settle()
        assert len(h.output()) == WINDOW_BYTES
        h.manager.ack("a", tid, h.of("terminal/output")[-1]["end"])
        await until(lambda: len(h.output()) == 409600)

    run(scenario, tmp_path)


def test_overflow_reports_gap(tmp_path):
    async def scenario(h):
        tid = h.open()
        h.queued["a"] = MAX_QUEUED_MESSAGES + 1  # nothing may be sent
        for i in range(100):
            h.ptys[0].feed(f"{i:04d}" * 256)  # 100 KB into a 64 KB ring
        await until(lambda: h.end(tid) == 102400)
        await settle()
        assert h.of("terminal/output") == []
        h.queued["a"] = MAX_QUEUED_MESSAGES
        await until(lambda: h.output().endswith("0099" * 256))  # retried without an ack
        first, *rest = h.of("terminal/output")
        assert first["gap"] == first["offset"] == 102400 - 65536
        assert all(p["gap"] == 0 for p in rest)
        assert len(h.output()) == 65536

    run(scenario, tmp_path, scrollback_kb=64)


def test_slow_client_does_not_block_approvals(tmp_path):
    async def scenario(h):
        connection = Connection(websocket=None, max_queue=200)  # nobody takes messages out
        h.manager._send = lambda conn, method, params: connection.send({"method": method, "params": params})
        h.manager._queued = lambda conn: connection.queue.qsize()
        tid = h.open()
        for _ in range(300):
            h.ptys[0].feed("y" * 8192)
        await until(lambda: h.end(tid) == 300 * 8192)
        await settle()
        assert connection.queue.qsize() <= MAX_QUEUED_MESSAGES + 1
        connection.send({"method": "session/request_permission"})
        assert connection.open and not connection._overflowed  # no 1013

    run(scenario, tmp_path)


def test_resume_from_offset_has_no_loss_or_repeat(tmp_path):
    async def scenario(h):
        grant = h.unlock()
        tid = h.open()
        h.ptys[0].feed("bir şey ")
        await until(lambda: h.output() == "bir şey ")
        seen_end = h.of("terminal/output")[-1]["end"]
        h.manager.drop_connection("a")
        h.ptys[0].feed("kopukken gelen ")
        await settle()
        h.manager.connect("b", "::1")
        assert h.manager.unlock("b", grant=grant) == {"grant": grant, "idleSeconds": IDLE}
        result = h.manager.attach("b", tid, seen_end)
        assert result["end"] == h.end(tid) and result["start"] == 0
        h.ptys[0].feed("sonrası")
        await until(lambda: h.output("b").endswith("sonrası"))
        assert h.output("a") + h.output("b") == "bir şey kopukken gelen sonrası"
        assert h.of("terminal/output", "b")[0]["offset"] == seen_end

    run(scenario, tmp_path)


def test_second_attach_takes_over(tmp_path):
    async def scenario(h):
        tid = h.open("a")
        h.ptys[0].feed("one ")
        await until(lambda: h.output("a") == "one ")
        h.unlock("b")
        h.manager.attach("b", tid)
        await until(lambda: h.output("b") == "one ")  # without fromOffset: all kept output
        h.ptys[0].feed("two")
        await until(lambda: h.output("b") == "one two")
        assert h.output("a") == "one "
        h.manager.detach("a", tid)  # not attached any more: changes nothing
        assert h.manager._tabs[tid].conn == "b"
        h.manager.detach("b", tid)
        assert h.manager._tabs[tid].conn is None
        for bad in (-1, "0", True, 1.5):
            with pytest.raises(InvalidTerminalParams):
                h.manager.attach("b", tid, bad)

    run(scenario, tmp_path)


# -------------------------------------------------------------- grants and idle


def calls(h, conn, tid):
    m = h.manager
    return {
        "open": lambda: m.open(conn, h.root, 80, 24),
        "list": lambda: m.list_terminals(conn),
        "attach": lambda: m.attach(conn, tid),
        "detach": lambda: m.detach(conn, tid),
        "input": lambda: m.input(conn, tid, "x"),
        "resize": lambda: m.resize(conn, tid, 80, 24),
    }


def test_every_terminal_method_needs_a_live_grant(tmp_path):
    async def scenario(h):
        tid = h.open("a")
        h.manager.connect("thief", "127.0.0.1")
        for name, call in calls(h, "thief", tid).items():
            locked("unlock_required", call)
        with pytest.raises(TerminalLocked):
            await h.manager.close("thief", tid)
        h.manager.ack("thief", tid, 10)
        h.clock.now += IDLE
        locked("idle", calls(h, "a", tid)["input"])
        for name, call in calls(h, "a", tid).items():
            locked("unlock_required", call)
        with pytest.raises(TerminalLocked):
            await h.manager.close("a", tid)
        assert len(h.ptys) == 1 and h.ptys[0].written == [] and h.trees[0].kills == 0

    run(scenario, tmp_path)


def test_idle_expiry_stops_output_and_only_open_and_input_extend(tmp_path):
    async def scenario(h):
        tid = h.open("a")
        grant = h.manager._grants["a"]
        h.clock.now += IDLE - 1
        h.ptys[0].feed("x")
        await until(lambda: h.output() == "x")
        h.manager.ack("a", tid, 1)
        h.manager.resize("a", tid, 90, 30)
        h.manager.list_terminals("a")
        h.manager.attach("a", tid, 1)
        h.manager.unlock("a", grant=grant)
        h.clock.now += 1
        h.ptys[0].feed("secret after the limit")
        await until(lambda: h.of("terminal/locked") != [])  # found by the output itself, no tick
        await settle()
        assert h.output() == "x"
        assert h.of("terminal/locked", "a") == [{"reason": "idle"}]
        assert h.manager._tabs[tid].conn is None and h.ptys[0].alive  # the shell keeps running
        locked("unlock_required", h.manager.unlock, "a", None, None, grant)

    run(scenario, tmp_path)


def test_emulator_auto_replies_do_not_extend_the_idle_clock(tmp_path):
    async def run():
        h = Harness(tmp_path)
        tid = h.open()
        h.clock.now += IDLE - 1
        for reply in ("\x1b[?1;2c", "\x1b[0n", "\x1b[12;40R", "\x1b[>0;276;0c\x1b[1;1R"):
            h.manager.input("a", tid, reply)  # still delivered, a program is waiting for it
        h.clock.now += 1
        h.manager.tick()
        assert h.of("terminal/locked", "a") == [{"reason": "idle"}]
        await h.manager.close_all("shutdown")

    asyncio.run(run())


def test_input_restarts_the_idle_clock_and_tick_locks(tmp_path):
    async def scenario(h):
        tid = h.open("a")
        for _ in range(3):
            h.clock.now += IDLE - 1
            h.manager.input("a", tid, "x")
        h.manager.tick()
        assert h.of("terminal/locked") == []
        h.clock.now += IDLE
        h.manager.tick()
        h.manager.tick()
        assert h.of("terminal/locked", "a") == [{"reason": "idle"}]

    run(scenario, tmp_path)


def test_lan_client_and_elevated_bridge_refused(tmp_path):
    async def scenario(h):
        for conn, peer in (("lan", "192.168.1.5"), ("unknown", None)):
            h.manager.connect(conn, peer)
        for conn in ("lan", "unknown", "never-connected"):
            for call in (lambda: h.manager.challenge(conn), lambda: h.manager.unlock(conn, "n", "m")):
                with pytest.raises(TerminalDisabled) as caught:
                    call()
                assert caught.value.reason == "insecure_transport"
        grant = h.unlock("a")
        h.manager.connect("lan", "192.168.1.5")
        with pytest.raises(TerminalDisabled):
            h.manager.unlock("lan", grant=grant)  # a grant does not travel over the LAN either

    run(scenario, tmp_path)

    async def elevated(h):
        with pytest.raises(TerminalDisabled) as caught:
            h.unlock()
        assert caught.value.reason == "elevated"

    run(elevated, tmp_path, elevated=True)


# ------------------------------------------------------------------------ limits


def test_max_tabs(tmp_path):
    async def scenario(h):
        first = h.open()
        h.open()
        with pytest.raises(TerminalFailed) as caught:
            h.open()
        assert caught.value.reason == "max_tabs" and len(h.ptys) == 2
        await h.manager.close("a", first)
        h.open()
        h.ptys[1].exit(0)  # an exited tab does not count either
        await until(lambda: h.of("terminal/exited")[-1]["reason"] == "exited")
        h.open()

    run(scenario, tmp_path, max_tabs=2)


@pytest.mark.parametrize("cols, rows", [(19, 24), (501, 24), (80, 4), (80, 201), ("80", 24), (80.0, 24), (True, 24)])
def test_bad_size_is_refused(tmp_path, cols, rows):
    async def scenario(h):
        h.unlock()
        with pytest.raises(InvalidTerminalParams):
            h.manager.open("a", h.root, cols, rows)
        assert h.ptys == []

    run(scenario, tmp_path)


def test_cwd_must_be_inside_the_roots(tmp_path):
    root = tmp_path / "root"
    root.mkdir()

    async def scenario(h):
        h.unlock()
        with pytest.raises(PathNotAllowed):
            h.manager.open("a", str(tmp_path), 80, 24)
        assert h.ptys == []

    run(scenario, root)


def test_no_job_means_no_terminal(tmp_path):
    async def scenario(h):
        h.unlock()
        with pytest.raises(TerminalFailed) as caught:
            h.manager.open("a", h.root, 80, 24)
        assert caught.value.reason == "start"
        assert h.terminated == [4000] and h.trees[0].kills == 0  # tree.kill() would run taskkill
        assert h.ptys[0].closed.is_set() and h.manager.list_terminals("a") == {"terminals": []}

    run(scenario, tmp_path, has_job=False)


def test_spawn_failure(tmp_path):
    async def scenario(h):
        h.unlock()

        def broken(*args):
            raise OSError("no")

        h.manager._spawn = broken
        with pytest.raises(TerminalFailed) as caught:
            h.manager.open("a", h.root, 80, 24)
        assert caught.value.reason == "start"

    run(scenario, tmp_path)


def test_pwsh_is_only_found_in_absolute_folders(tmp_path, monkeypatch):
    (tmp_path / "pwsh.exe").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        shell_path("pwsh", {"PATH": "."})
    assert shell_path("pwsh", {"PATH": str(tmp_path)}) == str(tmp_path / "pwsh.exe")


# ----------------------------------------------------------------------- closing


def test_shell_exit_sends_output_then_exited(tmp_path):
    async def scenario(h):
        tid = h.open()
        h.ptys[0].feed("bye")
        h.ptys[0].exit(7)
        await until(lambda: h.of("terminal/exited") != [])
        assert [m for _, m, _ in h.messages] == ["terminal/output", "terminal/exited"]
        assert h.of("terminal/exited") == [{"terminalId": tid, "exitCode": 7, "reason": "exited"}]
        assert h.trees[0].kills == 1 and h.ptys[0].closed.wait(2)
        [listed] = h.manager.list_terminals("a")["terminals"]
        assert (listed["state"], listed["exitCode"]) == ("exited", 7)
        with pytest.raises(TerminalNotFound):
            h.manager.input("a", tid, "x")
        h.manager.attach("a", tid)  # the output can still be read, followed by exited
        await until(lambda: len(h.of("terminal/exited")) == 2)
        await h.manager.close("a", tid)
        assert h.manager.list_terminals("a") == {"terminals": []}
        assert h.trees[0].kills == 1  # a second kill would taskkill a pid that may be reused

    run(scenario, tmp_path)


def test_close_by_client(tmp_path):
    async def scenario(h):
        tid = h.open()
        await h.manager.close("a", tid)
        assert h.trees[0].kills == 1 and h.ptys[0].closed.wait(2)
        assert h.of("terminal/exited", "a") == [{"terminalId": tid, "exitCode": 1, "reason": "client"}]
        with pytest.raises(TerminalNotFound):
            h.manager.input("a", tid, "x")
        with pytest.raises(TerminalNotFound):
            await h.manager.close("a", tid)
        assert h.of("terminal/locked") == []

    run(scenario, tmp_path)


def test_switch_off_closes_open_terminal_within_2s(tmp_path):
    async def scenario(h):
        tid = h.open()
        grant = h.manager._grants["a"]
        watcher = asyncio.create_task(h.manager.watch())
        h.on = False
        started = time.monotonic()
        await until(lambda: h.of("terminal/exited") != [], 2.0)
        assert time.monotonic() - started < 2.0
        watcher.cancel()
        assert h.of("terminal/exited") == [{"terminalId": tid, "exitCode": 1, "reason": "switched_off"}]
        assert h.of("terminal/locked") == [{"reason": "switched_off"}]
        h.on = True
        locked("unlock_required", h.manager.unlock, "a", None, None, grant)

    run(scenario, tmp_path)


def test_input_is_refused_at_once_when_switched_off(tmp_path):
    async def scenario(h):
        tid = h.open()
        h.on = False
        for call in (
            lambda: h.manager.input("a", tid, "x"),
            lambda: h.manager.open("a", h.root, 80, 24),
            lambda: h.manager.challenge("a"),
            lambda: h.manager.unlock("a", "n", "m"),
            lambda: h.manager.list_terminals("a"),
            lambda: h.manager.attach("a", tid),
        ):
            with pytest.raises(TerminalDisabled) as caught:
                call()
            assert caught.value.reason == "switched_off"
        assert h.trees[0].kills == 1 and h.ptys[0].written == []  # no watcher needed

    run(scenario, tmp_path)


def test_unreadable_switch_counts_as_off(tmp_path):
    async def scenario(h):
        h.manager._enabled = lambda: (_ for _ in ()).throw(OSError("unreadable"))
        h.manager.connect("a", "127.0.0.1")
        with pytest.raises(TerminalDisabled):
            h.manager.challenge("a")

    run(scenario, tmp_path)


@pytest.mark.parametrize("reason, told", [("token_rotated", True), ("shutdown", False)])
def test_close_all(tmp_path, reason, told):
    async def scenario(h):
        h.open("a")
        h.open("a")
        grant = h.manager._grants["a"]
        await h.manager.close_all(reason)
        assert [t.kills for t in h.trees] == [1, 1]
        assert [p["reason"] for p in h.of("terminal/exited")] == ([reason] * 2 if told else [])
        assert h.of("terminal/locked") == ([{"reason": reason}] if told else [])
        locked("unlock_required", h.manager.unlock, "a", None, None, grant)

    run(scenario, tmp_path)


def test_deleted_key_locks_as_token_rotated(tmp_path):
    async def scenario(h):
        h.open("a")
        h.auth._key = lambda: None  # rotate-token removed terminal.key
        h.manager.tick()
        assert h.of("terminal/locked", "a") == [{"reason": "token_rotated"}]

    run(scenario, tmp_path)


def test_connection_loss_keeps_the_shell_until_unused(tmp_path):
    async def scenario(h):
        h.open("a")
        h.manager.drop_connection("a")
        h.clock.now += UNUSED_SECONDS - 1
        h.manager.tick()
        assert h.trees[0].kills == 0
        h.clock.now += 1
        h.manager.tick()
        await until(lambda: h.manager._tabs == {})
        assert h.trees[0].kills == 1 and h.of("terminal/exited") == []  # nobody to tell

    run(scenario, tmp_path)


def test_terminal_data_never_reaches_a_log(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=terminal_module.log.name)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        h.manager.connect("a", "127.0.0.1")
        nonce = h.manager.challenge("a")["nonce"]
        mac = proof(KEY, nonce)
        grant = h.manager.unlock("a", nonce, mac)["grant"]
        tid = h.open()
        h.manager.input("a", tid, "MARKER-INPUT")
        h.ptys[0].feed("MARKER-OUTPUT")
        await until(lambda: h.output() == "MARKER-OUTPUT")

        def failing(data):
            raise OSError(data)  # an error message that repeats the input

        h.ptys[0].write = failing
        h.manager.input("a", tid, "MARKER-FAILED")
        await until(lambda: h.manager._tabs[tid].write_bytes == 0)
        await h.manager.close("a", tid)
        for secret in ("MARKER", nonce, mac, grant):
            assert secret not in caplog.text

    run(scenario, tmp_path)
