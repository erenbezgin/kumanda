"""The terminal against a real ConPTY, PowerShell and Job Object.

The shells load the user's profile, like the real feature; each test turns
PSReadLine's history file off so its commands are not kept.
"""

import asyncio
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kumanda_bridge.proctree import is_process_alive, kill_tree_fallback
from kumanda_bridge.termauth import TerminalAuth, proof
from kumanda_bridge.terminal import TerminalManager

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows ConPTY")

BRIDGE = Path(__file__).resolve().parent.parent
# The venv's python.exe is a launcher; the real interpreter keeps the tree predictable.
PYTHON = getattr(sys, "_base_executable", sys.executable)
KEY = bytes(range(32))
ESCAPES = re.compile(r"\x1b(\][^\x07\x1b]*(\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|.)")

# Run inside the terminal: a child in its own console, and an attempt to leave the job.
TREE_SCRIPT = """\
import os, subprocess, sys, time
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
child = subprocess.Popen(sleep, creationflags=subprocess.CREATE_NEW_CONSOLE, **quiet)
try:
    escaped = subprocess.Popen(sleep, creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet).pid
except OSError:
    escaped = 0
with open(sys.argv[1] + ".part", "w") as f:
    f.write(f"{os.getpid()} {child.pid} {escaped}")
os.replace(sys.argv[1] + ".part", sys.argv[1])
time.sleep(120)
"""

# A stand-in for the bridge: opens a terminal, starts the tree, then waits to be killed.
OWNER_SCRIPT = """\
import asyncio, os, sys
sys.path.insert(0, sys.argv[1])
from kumanda_bridge import config
from kumanda_bridge.termauth import TerminalAuth, proof
from kumanda_bridge.terminal import TerminalManager

config.temp_check = lambda path: False
KEY = bytes(range(32))

async def main():
    folder = sys.argv[2]
    auth = TerminalAuth(lambda: KEY, 600)
    manager = TerminalManager(auth, enabled=lambda: True, roots=[folder], send=lambda *a: None,
                              queued=lambda conn: 0)
    manager.connect("a", "127.0.0.1")
    nonce = manager.challenge("a")["nonce"]
    manager.unlock("a", nonce, proof(KEY, nonce))
    tid = manager.open("a", folder, 100, 30)["terminalId"]
    manager.input("a", tid, sys.argv[3])
    print(os.getpid(), manager._tabs[tid].pty.pid, flush=True)
    await asyncio.sleep(120)

asyncio.run(main())
"""


class Real:
    def __init__(self, folder):
        self.folder = str(folder)
        self.on = True
        self.text = ""
        self.exited = []
        self.manager = TerminalManager(
            TerminalAuth(lambda: KEY, 600),
            enabled=lambda: self.on,
            roots=[self.folder],
            send=self.send,
            queued=lambda conn: 0,
        )

    def send(self, conn, method, params):
        if method == "terminal/output":
            self.text += params["data"]
            self.manager.ack(conn, params["terminalId"], params["end"])
        elif method == "terminal/exited":
            self.exited.append(params["reason"])

    def open(self):
        self.manager.connect("a", "127.0.0.1")
        nonce = self.manager.challenge("a")["nonce"]
        self.manager.unlock("a", nonce, proof(KEY, nonce))
        self.tid = self.manager.open("a", self.folder, 120, 30)["terminalId"]
        self.pid = self.manager._tabs[self.tid].pty.pid

    def type(self, data):
        self.manager.input("a", self.tid, data)

    def plain(self, start=0):
        return ESCAPES.sub("", self.text[start:])

    async def wait(self, pattern, start=0, seconds=20.0):
        deadline = time.monotonic() + seconds
        while not re.search(pattern, self.plain(start)):
            assert time.monotonic() < deadline, f"{pattern!r} not in {self.plain(start)[-600:]!r}"
            await asyncio.sleep(0.05)

    async def ready(self):
        self.type("Set-PSReadLineOption -HistorySaveStyle SaveNothing; "
                  "function global:prompt { 'PS ' + (Get-Location) + '> ' }; 'rea' + 'dy-now'\r")
        await self.wait("ready-now")


def run(scenario, folder):
    async def main():
        real = Real(folder)
        try:
            real.open()
            await real.ready()
            await scenario(real)
        finally:
            await real.manager.close_all("shutdown")

    asyncio.run(main())


async def wait_dead(pids, seconds=10.0):
    deadline = time.monotonic() + seconds
    while any(is_process_alive(pid) for pid in pids):
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.05)
    return True


def tree_command(folder):
    script = folder / "tree.py"
    script.write_text(TREE_SCRIPT, encoding="utf-8")
    return f"& '{PYTHON}' '{script}' '{folder / 'pids.txt'}'\r"


async def tree_pids(folder, seconds=30.0):
    path = folder / "pids.txt"
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, "the process tree did not start"
        await asyncio.sleep(0.05)
    return [int(x) for x in path.read_text().split()]


def test_real_ctrl_c_tab_arrow(tmp_path):
    (tmp_path / "zzqx-sekme-tamamlama.txt").write_text("tab-worked", encoding="ascii")

    async def scenario(real):
        mark = len(real.text)
        real.type("ping -t 127.0.0.1\r")
        await real.wait(r"(?s)TTL=.*TTL=", mark)
        stopped = len(real.text)
        real.type("\x03")
        await real.wait(r"PS [^\r\n]*> ", stopped)  # Ctrl+C also flushes typed-ahead input
        real.type("'after' + '-ctrl-c'\r")  # only runs if ping stopped
        await real.wait("after-ctrl-c", mark)
        stopped = len(real.text)
        await asyncio.sleep(2.5)
        assert "TTL=" not in real.plain(stopped)

        mark = len(real.text)
        real.type("Get-Content .\\zzqx\t\r")
        await real.wait("tab-worked", mark)

        mark = len(real.text)
        real.type('$n = 1 + $n; "count=$n"\r')
        await real.wait("count=1", mark)
        real.type("\x1b[A\r")  # Up, Enter
        await real.wait("count=2", mark)

        mark = len(real.text)
        # The emoji is made by the shell: PSReadLine redraws a *typed* one half a
        # surrogate pair at a time, which shows as U+FFFD whatever the transport does.
        real.type("'ş ğ ı İ ' + '中' + [char]::ConvertFromUtf32(0x1F600)\r")
        await real.wait("ş ğ ı İ 中😀", mark)
        assert "\ufffd" not in real.text

    run(scenario, tmp_path)


@pytest.mark.parametrize("how", ["client", "switched_off", "token_rotated", "shutdown"])
def test_real_close_kills_grandchildren(tmp_path, how):
    pids = []

    async def scenario(real):
        real.type(tree_command(tmp_path))
        python, child, escaped = await tree_pids(tmp_path)
        pids.extend([real.pid, python, child] + ([escaped] if escaped else []))
        assert escaped == 0, "a child left the terminal's job"
        assert all(is_process_alive(pid) for pid in pids)
        if how == "client":
            await real.manager.close("a", real.tid)
        elif how == "switched_off":
            real.on = False
            real.manager.tick()
        else:
            await real.manager.close_all(how)
        assert await wait_dead(pids, 2.0 if how == "switched_off" else 5.0)
        if how != "shutdown":
            deadline = time.monotonic() + 5
            while not real.exited and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert real.exited == [how]

    try:
        run(scenario, tmp_path)
    finally:
        for pid in pids:
            if is_process_alive(pid):
                kill_tree_fallback(pid)


def test_real_shell_exit_ends_what_it_left_running(tmp_path):
    async def scenario(real):
        mark = len(real.text)
        real.type("$p = Start-Process -PassThru -NoNewWindow ping -ArgumentList '-t','127.0.0.1'; "
                  "'left=' + $p.Id + ';'\r")
        await real.wait(r"left=\d+;", mark)
        left = int(re.search(r"left=(\d+);", real.plain(mark)).group(1))
        real.type("exit 5\r")
        assert await wait_dead([real.pid, left])
        await asyncio.sleep(0.5)
        assert real.exited == ["exited"]
        [listed] = real.manager.list_terminals("a")["terminals"]
        assert (listed["state"], listed["exitCode"]) == ("exited", 5)

    run(scenario, tmp_path)


def _children(pid):
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={int(pid)}').ProcessId"],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return [int(x) for x in result.stdout.split()]


def test_real_bridge_crash_kills_tree(tmp_path):
    owner_script = tmp_path / "owner.py"
    owner_script.write_text(OWNER_SCRIPT, encoding="utf-8")
    owner = subprocess.Popen(
        [sys.executable, str(owner_script), str(BRIDGE), str(tmp_path), tree_command(tmp_path)],
        stdout=subprocess.PIPE, text=True,
    )
    pids, owner_pid = [], None
    try:
        owner_pid, shell = map(int, owner.stdout.readline().split())
        python, child, escaped = asyncio.run(tree_pids(tmp_path))
        assert escaped == 0
        # The job's processes, plus the console host the owner started for the ConPTY.
        pids = list(dict.fromkeys([shell, python, child] + _children(owner_pid)))
        assert all(is_process_alive(pid) for pid in (shell, python, child))
        os.kill(owner_pid, signal.SIGTERM)  # TerminateProcess: no cleanup code runs
        assert asyncio.run(wait_dead(pids)), [pid for pid in pids if is_process_alive(pid)]
    finally:
        if owner_pid and is_process_alive(owner_pid):
            os.kill(owner_pid, signal.SIGTERM)
        owner.kill()
        owner.wait(timeout=10)
        for pid in pids:
            if is_process_alive(pid):
                kill_tree_fallback(pid)
