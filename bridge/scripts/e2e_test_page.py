r"""End-to-end test: the bridge with real Claude, driven through its HTML test page.

Needs nothing running beforehand. The script creates a throwaway workspace
(config, data dir, an allowed project folder and a folder outside it), starts
its own bridge on a free port, opens the test page in headless Edge (or Chrome)
over the DevTools protocol and uses the page the way a person would:

  1. pairing URL: the token is read from the #fragment and leaves the address bar
  2. connect
  3. a folder outside allowed_roots is refused (-32001)
  4. start a session in the project folder
  5. deny a Write with a note: Claude carries on, the file is not written
  6. reload the page while an approval is pending: the same approval comes back; allow it
  7. deny_and_stop: the turn ends as cancelled_by_user, not as an error
  8. close the session: the Claude process and everything it started are gone

It uses your Claude Code login and settings and costs three short turns of usage.

Run from bridge/ on Windows:

    .venv\Scripts\python scripts\e2e_test_page.py
    .venv\Scripts\python scripts\e2e_test_page.py --keep    # keep logs and screenshots

Exit code 0 means every step passed. On failure the workspace is kept and its
path is printed (bridge.log, screenshots).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import websockets

BRIDGE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRIDGE_DIR))

from kumanda_bridge.proctree import is_process_alive  # noqa: E402

PROMPT_WRITE = (
    "Bu klasörde hello.txt adında bir dosya oluştur ve içine yalnızca selam yaz. "
    "Sadece Write aracını kullan, başka hiçbir araç kullanma."
)
PROMPT_APPROVE = (
    "Tamam, şimdi izin veriyorum: hello.txt dosyasını oluştur ve içine yalnızca selam yaz. "
    "Sadece Write aracını kullan."
)
PROMPT_STOP = "Şimdi bye.txt adında bir dosya oluştur, içine güle güle yaz. Sadece Write aracını kullan."
DENY_NOTE = "Şimdilik hayır, önce bana sor."
ONLY_WRITE_NOTE = "Sadece Write aracını kullan."

# Expressions evaluated in the page; window.kumandaTest is the page's state object.
TURN_ENDS = "kumandaTest.events.filter(e => e.update.sessionUpdate === 'turn_end')"
SESSION_IDLE = (
    "(() => { const s = kumandaTest.sessions.get(kumandaTest.current);"
    " return !!s && s.state === 'idle' && !document.querySelector('#send').disabled })()"
)
SESSION_CLOSED = (
    "(() => { const s = kumandaTest.sessions.get(kumandaTest.current); return !!s && s.state === 'closed' })()"
)
OPEN_CARD = (
    "(() => { const c = [...document.querySelectorAll('.perm')].find(c => !c.querySelector('button').disabled);"
    " return c ? {id: c.dataset.id, tool: c.dataset.tool, title: c.querySelector('strong').textContent} : null })()"
)
CONN_INFO = "document.querySelector('#conn-info').textContent"

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def expect(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def http_json(url: str, timeout: float = 2) -> Any:
    with _NO_PROXY.open(url, timeout=timeout) as response:
        return json.load(response)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


# ------------------------------------------------------------- process tree

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _TH32CS_SNAPPROCESS = 0x00000002
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    def process_parents() -> dict[int, int]:
        """pid -> parent pid for every running process."""
        snapshot = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        parents: dict[int, int] = {}
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                parents[entry.th32ProcessID] = entry.th32ParentProcessID
                ok = _k32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snapshot)
        return parents

else:

    def process_parents() -> dict[int, int]:
        return {}


def descendants(root: int) -> set[int]:
    parents = process_parents()
    found: set[int] = set()
    frontier = {root}
    while frontier:
        children = {pid for pid, parent in parents.items() if parent in frontier and pid != root and pid not in found}
        found |= children
        frontier = children
    return found


async def wait_until_dead(pids: set[int], timeout: float) -> set[int]:
    deadline = time.monotonic() + timeout
    alive = {pid for pid in pids if is_process_alive(pid)}
    while alive and time.monotonic() < deadline:
        await asyncio.sleep(0.25)
        alive = {pid for pid in alive if is_process_alive(pid)}
    return alive


# ---------------------------------------------------------------- workspace


class Workspace:
    """Throwaway folders: allowed root with one project, a folder outside it, bridge data."""

    def __init__(self, root: Path):
        self.root = root
        self.projects = root / "projects"
        self.project = self.projects / "demo"
        self.outside = root / "outside"
        self.data = root / "data"
        self.config = root / "config.toml"
        self.bridge_log = root / "bridge.log"
        self.profile = root / "browser-profile"
        self.shots = root / "shots"
        for folder in (self.project, self.outside, self.data, self.shots):
            folder.mkdir(parents=True, exist_ok=True)

    def write_config(self, port: int, cli_path: str | None) -> None:
        # json.dumps gives a valid TOML basic string (backslashes and non-ASCII escaped).
        lines = [
            f"allowed_roots = [{json.dumps(str(self.projects))}]",
            "",
            "[server]",
            'host = "127.0.0.1"',
            f"port = {port}",
            "",
            "[claude]",
            f"cli_path = {json.dumps(cli_path or '')}",
            "",
            "[permissions]",
            "timeout_seconds = 600",
            "",
            "[storage]",
            f"data_dir = {json.dumps(str(self.data))}",
        ]
        self.config.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def remove(self) -> None:
        for _ in range(10):  # the browser may hold profile files for a moment after exit
            shutil.rmtree(self.root, ignore_errors=True)
            if not self.root.exists():
                return
            time.sleep(0.5)


# ------------------------------------------------------------------- bridge


class BridgeProcess:
    def __init__(self, workspace: Workspace, port: int):
        self.workspace = workspace
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.proc: subprocess.Popen[bytes] | None = None
        self._log_file: Any = None

    def start(self) -> None:
        self._log_file = open(self.workspace.bridge_log, "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "kumanda_bridge", "--config", str(self.workspace.config)],
            cwd=BRIDGE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
            # Own process group: Ctrl+C in this console does not hit the bridge,
            # and stop() can send it a Ctrl+Break for a clean shutdown.
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )

    def wait_healthy(self, timeout: float = 60) -> None:
        assert self.proc is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the bridge exited with code {self.proc.returncode}")
            with contextlib.suppress(OSError, ValueError):
                if http_json(f"{self.url}/healthz").get("ok"):
                    return
            time.sleep(0.25)
        raise TimeoutError("the bridge did not answer /healthz in time")

    @property
    def token(self) -> str:
        return (self.workspace.data / "token").read_text(encoding="utf-8").strip()

    def log_text(self) -> str:
        return self.workspace.bridge_log.read_text(encoding="utf-8", errors="replace")

    def claude_pid(self, session_id: str) -> int | None:
        match = re.search(rf"session {re.escape(session_id)}: claude pid=(\d+)", self.log_text())
        return int(match.group(1)) if match else None

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                if os.name == "nt":
                    self.proc.send_signal(signal.CTRL_BREAK_EVENT)  # uvicorn shuts down on SIGBREAK
                else:
                    self.proc.send_signal(signal.SIGINT)
                self.proc.wait(20)
            except (OSError, subprocess.TimeoutExpired):
                kill_tree(self.proc.pid)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(10)
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None


# ------------------------------------------------------------------ browser


def find_browser(explicit: str | None) -> str:
    if explicit:
        expect(Path(explicit).is_file(), f"browser not found: {explicit}")
        return explicit
    candidates: list[Path] = []
    for vendor, exe in (("Microsoft/Edge", "msedge.exe"), ("Google/Chrome", "chrome.exe")):
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                candidates.append(Path(base, *vendor.split("/"), "Application", exe))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    for name in ("msedge", "chrome", "chromium", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("neither Edge nor Chrome was found; pass --browser PATH")


class Browser:
    def __init__(self, exe: str, profile: Path, headless: bool = True):
        self.exe = exe
        self.profile = profile
        self.headless = headless
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self, timeout: float = 30) -> str:
        """Start the browser; returns the DevTools WebSocket URL of its tab."""
        args = [
            self.exe,
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            f"--user-data-dir={self.profile}",
            "--remote-debugging-port=0",  # the chosen port is written to DevToolsActivePort
            "--window-size=1000,1300",
            "about:blank",
        ]
        if self.headless:
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = self.profile / "DevToolsActivePort"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError, ValueError, StopIteration, IndexError):
                port = int(port_file.read_text(encoding="utf-8").split()[0])
                targets = http_json(f"http://127.0.0.1:{port}/json/list")
                return next(t for t in targets if t["type"] == "page")["webSocketDebuggerUrl"]
            time.sleep(0.2)
        raise TimeoutError("the browser's DevTools endpoint did not come up")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            kill_tree(self.proc.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(10)


class Page:
    """One browser tab, driven over the Chrome DevTools protocol."""

    def __init__(self, ws: Any, shots: Path):
        self.ws = ws
        self.shots = shots
        self.next_id = 0
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.errors: list[str] = []
        self._reader: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._reader = asyncio.create_task(self._read())
        await self.send("Runtime.enable")
        await self.send("Page.enable")

    async def _read(self) -> None:
        async for raw in self.ws:
            message = json.loads(raw)
            if "id" in message:
                future = self.pending.pop(message["id"], None)
                if future is not None and not future.done():
                    future.set_result(message)
            elif message.get("method") == "Runtime.exceptionThrown":
                self.errors.append(json.dumps(message["params"]["exceptionDetails"])[:300])
            elif message.get("method") == "Runtime.consoleAPICalled" and message["params"]["type"] == "error":
                args = message["params"]["args"]
                self.errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in args))

    async def send(self, method: str, **params: Any) -> dict[str, Any]:
        self.next_id += 1
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.pending[self.next_id] = future
        await self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        response = await asyncio.wait_for(future, 60)
        if "error" in response:
            raise RuntimeError(f"{method}: {response['error']}")
        return response.get("result", {})

    async def js(self, expression: str) -> Any:
        result = await self.send("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise RuntimeError(f"JS error in {expression[:80]!r}: {result['exceptionDetails']}")
        return result["result"].get("value")

    async def wait(self, expression: str, what: str, timeout: float = 240) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = await self.js(expression)
            if value:
                return value
            await asyncio.sleep(0.3)
        raise TimeoutError(f"timed out waiting for: {what}")

    async def click(self, selector: str) -> None:
        clicked = await self.js(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)});"
            f" if (!e || e.disabled) return false; e.click(); return true; }})()"
        )
        expect(clicked, f"cannot click {selector}")

    async def fill(self, selector: str, value: str) -> None:
        filled = await self.js(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)});"
            f" if (!e) return false; e.value = {json.dumps(value)}; return true; }})()"
        )
        expect(filled, f"no element {selector}")

    async def goto(self, url: str) -> None:
        # Leave the page first: the same URL with only a new #fragment is a
        # same-document navigation and would not reload the page.
        await self.send("Page.navigate", url="about:blank")
        await self.wait("location.href === 'about:blank' && document.readyState === 'complete'", "blank page", 30)
        await self.send("Page.navigate", url=url)
        await self.wait("document.readyState === 'complete' && !!window.kumandaTest", "test page", 30)

    async def shot(self, name: str) -> Path:
        result = await self.send("Page.captureScreenshot", format="png", captureBeyondViewport=True)
        path = self.shots / f"{name}.png"
        path.write_bytes(base64.b64decode(result["data"]))
        return path


# ----------------------------------------------------------------- scenario

OnWrite = Callable[[dict[str, Any]], Awaitable[None]]


async def answer(page: Page, card_id: str, option: str, note: str = "") -> None:
    card = f'.perm[data-id="{card_id}"]'
    if note:
        await page.fill(f"{card} .perm-note", note)
    await page.click(f'{card} [data-option="{option}"]')


async def turn_count(page: Page) -> int:
    return await page.js(f"{TURN_ENDS}.length")


async def run_turn(
    page: Page, turns_before: int, on_write: OnWrite, label: str, timeout: float, handled: set[str] | None = None
) -> dict[str, Any]:
    """Wait for the turn to end. Write approvals go to on_write, any other tool is denied."""
    handled = set() if handled is None else handled
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await turn_count(page) > turns_before:
            return await page.js(f"{TURN_ENDS}[{turns_before}].update")
        card = await page.js(OPEN_CARD)
        if card and card["id"] not in handled:
            handled.add(card["id"])
            log(f"   approval request: {card['tool']}: {card['title']}")
            if card["tool"] == "Write":
                await on_write(card)
            else:
                await answer(page, card["id"], "deny", ONLY_WRITE_NOTE)
        await asyncio.sleep(0.3)
    raise TimeoutError(f"step {label}: the turn did not end")


async def wait_for_write_card(page: Page, turns_before: int, label: str, timeout: float) -> dict[str, Any]:
    """Wait for a Write approval, denying any other tool Claude asks for first."""
    handled: set[str] = set()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        expect(await turn_count(page) == turns_before, f"step {label}: the turn ended without asking for Write")
        card = await page.js(OPEN_CARD)
        if card and card["id"] not in handled:
            if card["tool"] == "Write":
                return card
            handled.add(card["id"])
            log(f"   denying {card['tool']}: {card['title']}")
            await answer(page, card["id"], "deny", ONLY_WRITE_NOTE)
        await asyncio.sleep(0.3)
    raise TimeoutError(f"step {label}: no Write approval arrived")


def describe_end(end: dict[str, Any]) -> str:
    cost = end.get("costUsd")  # as reported by the agent (Claude: the session's running total)
    cost_text = f", costUsd={cost:.4f}" if isinstance(cost, (int, float)) else ""
    return f"turn_end {end.get('status')}/{end.get('stopReason')}{cost_text}"


async def scenario(page: Page, bridge: BridgeProcess, workspace: Workspace, turn_timeout: float) -> None:
    pairing = f"{bridge.url}/#token={bridge.token}"
    hello = workspace.project / "hello.txt"
    bye = workspace.project / "bye.txt"

    await page.goto(pairing)
    expect(await page.js("document.querySelector('#token').value.length >= 40"), "token not prefilled")
    expect(await page.js("location.hash === ''"), "the token stayed in the address bar")
    log("1. pairing URL opened: the token came from the #fragment and left the address bar")

    await page.click("#connect")
    await page.wait("kumandaTest.connected", "connected", 30)
    log(f"2. connected: {await page.js(CONN_INFO)}")

    await page.fill("#cwd", str(workspace.outside))
    await page.click("#new-session")
    refused = await page.wait(
        "[...document.querySelectorAll('#log .error')].map(x => x.textContent)"
        ".find(t => t.includes('session/new')) || null",
        "refusal of the outside folder",
        30,
    )
    expect("-32001" in refused, f"expected -32001, got: {refused}")
    log(f"3. folder outside allowed_roots refused: {refused}")

    await page.fill("#cwd", str(workspace.project))
    await page.click("#new-session")
    await page.wait(SESSION_IDLE, "session idle", 120)
    session_id = await page.js("kumandaTest.current")
    log(f"4. session started: {session_id}")

    async def deny_with_note(card: dict[str, Any]) -> None:
        await page.shot("1-write-approval")
        await answer(page, card["id"], "deny", DENY_NOTE)

    await page.fill("#prompt", PROMPT_WRITE)
    await page.click("#send")
    end = await run_turn(page, 0, deny_with_note, "5", turn_timeout)
    expect(end["status"] == "completed", f"a plain deny should let the turn finish: {end}")
    expect(not hello.exists(), "hello.txt was written despite the denial")
    notes = await page.js(
        "kumandaTest.events.filter(e => e.update.sessionUpdate === 'permission_resolved'"
        " && e.update.optionId === 'deny').map(e => e.update.note)"
    )
    expect(DENY_NOTE in notes, f"the note is missing from permission_resolved: {notes}")
    log(f"5. Write denied with a note -> {describe_end(end)}; hello.txt not written")

    await page.wait(SESSION_IDLE, "idle before turn 2", 60)
    turns_before = await turn_count(page)
    await page.fill("#prompt", PROMPT_APPROVE)
    await page.click("#send")
    first = await wait_for_write_card(page, turns_before, "6", turn_timeout)
    log(f"6. Write approval pending ({first['title']}); reloading the page before answering")
    await page.goto(pairing)
    await page.click("#connect")
    await page.wait("kumandaTest.connected", "reconnected", 30)
    log(f"   reconnected: {await page.js(CONN_INFO)}")
    again = await page.wait(OPEN_CARD, "the pending approval after the reload", 30)
    expect(again["id"] == first["id"], f"a different approval came back: {again} vs {first}")
    await page.shot("2-pending-after-reload")
    log(f"   the same approval came back: {again['id']}")

    async def allow(card: dict[str, Any]) -> None:
        await answer(page, card["id"], "allow")

    turns_before = await turn_count(page)
    await allow(again)
    end = await run_turn(page, turns_before, allow, "6", turn_timeout, handled={again["id"]})
    content = hello.read_text(encoding="utf-8") if hello.exists() else None
    expect(content is not None and "selam" in content, f"hello.txt content: {content!r}")
    log(f"   allowed -> {describe_end(end)}; hello.txt = {content!r}")

    async def deny_and_stop(card: dict[str, Any]) -> None:
        await answer(page, card["id"], "deny_and_stop")

    await page.wait(SESSION_IDLE, "idle before turn 3", 60)
    turns_before = await turn_count(page)
    await page.fill("#prompt", PROMPT_STOP)
    await page.click("#send")
    end = await run_turn(page, turns_before, deny_and_stop, "7", turn_timeout)
    expect(end["status"] == "cancelled_by_user" and end["isError"] is False, f"expected cancelled_by_user: {end}")
    expect(not bye.exists(), "bye.txt was written despite deny_and_stop")
    log(f"7. deny_and_stop -> {describe_end(end)} (subtype {end.get('subtype')}, "
        f"terminalReason {end.get('terminalReason')}); bye.txt not written")

    await page.wait(SESSION_IDLE, "idle before close", 60)
    pid = bridge.claude_pid(session_id)
    expect(pid is not None, "the claude pid is not in bridge.log")
    assert pid is not None
    expect(is_process_alive(pid), f"claude (pid {pid}) is not running before close")
    tree = {pid} | descendants(pid)
    await page.click("#close-session")
    await page.wait(SESSION_CLOSED, "session closed", 60)
    alive = await wait_until_dead(tree, 15)
    expect(not alive, f"still running after the session closed: {sorted(alive)}")
    log(f"8. session closed: claude (pid {pid}) and its {len(tree) - 1} child process(es) are gone")

    await page.shot("3-final")
    expect(not page.errors, f"errors in the page console: {page.errors}")


async def drive(devtools_url: str, bridge: BridgeProcess, workspace: Workspace, turn_timeout: float) -> None:
    async with websockets.connect(devtools_url, max_size=50_000_000, proxy=None) as ws:
        page = Page(ws, workspace.shots)
        await page.start()
        await scenario(page, bridge, workspace, turn_timeout)


# --------------------------------------------------------------------- main


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", action="store_true", help="keep the workspace (logs, screenshots) after a pass")
    parser.add_argument("--browser", help="path to msedge.exe or chrome.exe (default: found automatically)")
    parser.add_argument("--show", action="store_true", help="show the browser window instead of running headless")
    parser.add_argument("--cli-path", help="claude.exe to use (default: the bridge's own discovery)")
    parser.add_argument("--port", type=int, default=0, help="bridge port (default: a free one)")
    parser.add_argument("--turn-timeout", type=float, default=300, help="seconds one Claude turn may take")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    workspace = Workspace(Path(tempfile.mkdtemp(prefix="kumanda-e2e-")))
    port = args.port or free_port()
    workspace.write_config(port, args.cli_path)
    bridge = BridgeProcess(workspace, port)
    browser: Browser | None = None
    passed = False
    try:
        browser = Browser(find_browser(args.browser), workspace.profile, headless=not args.show)
        bridge.start()
        bridge.wait_healthy()
        log(f"bridge running at {bridge.url} (workspace {workspace.root})")
        devtools_url = browser.start()
        log(f"browser: {browser.exe}")
        asyncio.run(drive(devtools_url, bridge, workspace, args.turn_timeout))
        passed = True
    except KeyboardInterrupt:
        log("interrupted")
    except Exception as e:
        log(f"FAILED: {e}")
        traceback.print_exc()
    finally:
        if browser is not None:
            browser.stop()
        bridge.stop()

    if passed:
        log("E2E PASSED")
    else:
        if workspace.bridge_log.exists():
            tail = bridge.log_text().splitlines()[-30:]
            print("--- last lines of bridge.log ---", *tail, "---", sep="\n", flush=True)
        log("E2E FAILED")
    if passed and not args.keep:
        workspace.remove()
    else:
        log(f"workspace kept: {workspace.root}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
