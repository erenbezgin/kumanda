"""Regression tests for the security audit findings (M1-M5, C2-C9, N2-N4)."""

import asyncio
import base64
import hashlib
import os
import shutil
import subprocess
import threading
import time
import winreg
from pathlib import Path

import pytest

from kumanda_bridge import checks, config, files, filepolicy, gitview, rules, switches, winfs
from kumanda_bridge import server as server_module
from kumanda_bridge.config import PathNotAllowed
from kumanda_bridge.filepolicy import BLOCKED_HARD_LINK, BLOCKED_OUTSIDE, Blocked, FileContext
from kumanda_bridge.permissions import PermissionBroker
from kumanda_bridge.store import Store
from kumanda_bridge.termauth import TerminalAuth, TerminalDisabled
from kumanda_bridge.terminal import TerminalNotFound

from server_harness import Harness as ServerHarness, connected, wait_for
from test_gitview import GIT, git
from test_terminal import IDLE, run, until

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows NTFS behaviour")


def junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


@pytest.fixture
def ws(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    root, outside = base / "proj", base / "outside"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "in.txt").write_text("x")
    outside.mkdir()
    (outside / "MARKER-outside.txt").write_text("OUTSIDE-CONTENT")
    return root, outside, FileContext(roots=(str(root),))


def long_tail(folder: Path, total: int) -> str:
    """Create a file below ``folder`` whose full path is ``total`` characters long."""
    name = "deep.txt"
    sub = str(folder) + "\\" + "s" * (total - len(str(folder)) - len(name) - 2)
    os.mkdir("\\\\?\\" + sub)
    full = sub + "\\" + name
    with open("\\\\?\\" + full, "w") as f:
        f.write("PRECIOUS")
    return full


def forbid_recycle(monkeypatch):
    def fail(*_a):
        raise AssertionError("must be refused before anything reaches the shell")

    monkeypatch.setattr(winfs, "recycle", fail)


# ------------------------------------------------------------------- M1 recycle


@pytest.mark.parametrize("total", [250, 262, 300])
def test_folder_with_a_long_descendant_is_refused_before_anything(ws, monkeypatch, total):
    root, _, ctx = ws
    folder = root / "d"
    folder.mkdir()
    (folder / "short.txt").write_text("PRECIOUS")
    full = long_tail(folder, total)
    assert len(full) == total
    forbid_recycle(monkeypatch)
    with pytest.raises(files.FileOperationFailed) as caught:
        files.delete(ctx, str(folder), items=3)
    assert caught.value.reason == "no_recycle_bin"
    assert os.path.exists("\\\\?\\" + full) and (folder / "short.txt").exists()


def test_recycle_refuses_a_250_character_path(monkeypatch):
    monkeypatch.setattr(winfs, "_check_recycle_bin", lambda *_a: None)
    monkeypatch.setattr(winfs._shell32, "SHFileOperationW", lambda *_a: pytest.fail("shell called"))
    with pytest.raises(OSError):
        winfs.recycle("C:\\" + "a" * 247, 1)


def test_size_needs_a_margin_below_capacity(monkeypatch):
    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

    def value(_key, name):
        if name == "NoRecycleFiles":
            raise FileNotFoundError
        return (0 if name == "NukeOnDelete" else 100, winreg.REG_DWORD)

    monkeypatch.setattr(winfs.winreg, "OpenKey", lambda *_a: Key())
    monkeypatch.setattr(winfs.winreg, "QueryValueEx", value)
    with pytest.raises(winfs.NoRecycleBin):
        winfs._check_recycle_bin("C:\\x", 100 * 1024 * 1024 - 1024)
    winfs._check_recycle_bin("C:\\x", 80 * 1024 * 1024)


def test_delete_that_never_reached_the_bin_is_not_reported_as_recycled(ws, monkeypatch):
    root, _, ctx = ws
    victim = root / "gone.txt"
    victim.write_text("x")
    version = files.stat(ctx, str(victim))["version"]

    def permanent(_op):  # what the shell does when it cannot use the bin
        os.unlink(victim)
        return 0

    monkeypatch.setattr(winfs, "_check_recycle_bin", lambda *_a: None)
    monkeypatch.setattr(winfs._shell32, "SHFileOperationW", permanent)
    with pytest.raises(files.FileOperationFailed) as caught:
        files.delete(ctx, str(victim), version=version)
    assert caught.value.reason == "not_in_bin"


@pytest.mark.parametrize("version", [1, 2])
def test_bin_index_file_is_read(tmp_path, version):
    path = "C:\\p\\ç.txt"
    head = version.to_bytes(8, "little") + bytes(16)
    encoded = (path + "\0").encode("utf-16-le")
    if version == 2:
        head += (len(path) + 1).to_bytes(4, "little")
    else:
        encoded = encoded.ljust(520, b"\0")
    index = tmp_path / "$Iabc"
    index.write_bytes(head + encoded)
    assert winfs.bin_original_path(str(index)) == path


@pytest.mark.skipif(os.environ.get("KUMANDA_RECYCLE_TEST") != "1", reason="set KUMANDA_RECYCLE_TEST=1")
def test_real_bin_entry_is_confirmed_and_long_folder_stays(ws):
    root, _, ctx = ws
    tag = f"kumanda_fix_{os.getpid()}_{time.time_ns()}"
    victim, folder = root / f"{tag}.txt", root / f"{tag}_dir"
    victim.write_text("tiny")
    folder.mkdir()
    (folder / "a.txt").write_text("tiny")
    drive = str(root)[0]
    before = winfs._bin_index_files(drive)
    try:
        assert files.delete(ctx, str(victim), version=files.stat(ctx, str(victim))["version"]) == {"recycled": True}
        assert files.delete(ctx, str(folder), items=1) == {"recycled": True}
        originals = {winfs.bin_original_path(i) for i in winfs._bin_index_files(drive) - before}
        assert {str(victim), str(folder)} <= originals
        deep = root / f"{tag}_deep"
        deep.mkdir()
        full = long_tail(deep, 262)
        with pytest.raises(files.FileOperationFailed):
            files.delete(ctx, str(deep), items=2)
        assert os.path.exists("\\\\?\\" + full)
    finally:  # only the entries this test made
        for index in winfs._bin_index_files(drive) - before:
            if tag in (winfs.bin_original_path(index) or ""):
                head, name = os.path.split(index)
                payload = os.path.join(head, "$R" + name[2:])
                if os.path.isdir(payload):
                    shutil.rmtree(payload, ignore_errors=True)
                elif os.path.exists(payload):
                    os.unlink(payload)
                os.unlink(index)


def test_folder_delete_checks_hard_links(ws, monkeypatch):
    root, outside, ctx = ws
    folder = root / "d"
    folder.mkdir()
    os.link(outside / "MARKER-outside.txt", folder / "innocent.txt")
    forbid_recycle(monkeypatch)
    with pytest.raises(Blocked) as caught:
        files.delete(ctx, str(folder), items=1)
    assert caught.value.reason == BLOCKED_HARD_LINK


# ------------------------------------------------------------- M2 idle clock

XTERM_REPLIES = [
    "\x1b[?1;2c", "\x1b[>0;0;0c", "\x1bP!|00000000\x1b\\", "\x1b[0n", "\x1b[5;10R", "\x1b[8;24;80t",
    "\x1b[I", "\x1b[O", "\x1b]11;rgb:0000/0000/0000\x07", "\x1b]10;rgb:ffff/ffff/ffff\x1b\\",
    "\x1bP1$r0m\x1b\\", "\x1b[?2004;1$y", "\x1b[0n\x1b[1;1R",
]


@pytest.mark.parametrize("reply", XTERM_REPLIES)
def test_emulator_replies_do_not_extend_the_idle_clock(tmp_path, reply):
    async def scenario(h):
        tab = h.open()
        h.clock.now += IDLE - 1
        h.manager.input("a", tab, reply)
        await until(lambda: h.ptys[0].written == [reply])
        h.clock.now += 2
        h.manager.tick()
        assert h.of("terminal/locked", "a")

    run(scenario, tmp_path)


@pytest.mark.parametrize(("data", "auto", "locked"), [
    ("anything", True, True),
    ("\x1b[0nls\r", None, False),
    ("x", False, False),
])
def test_auto_flag_and_mixed_input(tmp_path, data, auto, locked):
    async def scenario(h):
        tab = h.open()
        h.clock.now += IDLE - 1
        h.manager.input("a", tab, data, auto)
        h.clock.now += 2
        h.manager.tick()
        assert bool(h.of("terminal/locked", "a")) is locked

    run(scenario, tmp_path)


# -------------------------------------------------------------- C2 C3 C4 C5


def test_input_and_resize_only_from_the_attached_connection(tmp_path):
    async def scenario(h):
        tab = h.open("a")
        h.unlock("b")
        with pytest.raises(TerminalNotFound):
            h.manager.input("b", tab, "x")
        with pytest.raises(TerminalNotFound):
            h.manager.resize("b", tab, 100, 30)
        h.manager.attach("b", tab)
        h.manager.input("b", tab, "x")
        with pytest.raises(TerminalNotFound):
            h.manager.input("a", tab, "x")

    run(scenario, tmp_path)


@pytest.mark.parametrize("method", ["detach", "resize", "close"])
def test_switched_off_refuses_detach_resize_close(tmp_path, method):
    async def scenario(h):
        tab = h.open()
        h.on = False
        args = (100, 30) if method == "resize" else ()
        with pytest.raises(TerminalDisabled):
            result = getattr(h.manager, method)("a", tab, *args)
            if asyncio.iscoroutine(result):
                await result
        assert h.of("terminal/locked", "a")[0]["reason"] == "switched_off"

    run(scenario, tmp_path)


def test_output_stops_the_moment_the_key_changes(tmp_path):
    async def scenario(h):
        h.open()
        key = [bytes(32)]
        h.auth._key = lambda: key[0]
        h.ptys[0].feed("SECRET-AFTER-ROTATION")
        await asyncio.sleep(0.1)
        assert "SECRET-AFTER-ROTATION" not in h.output()

    run(scenario, tmp_path)


def test_unreadable_key_is_not_paired_and_never_raises():
    def broken():
        raise ValueError("bad key")

    auth = TerminalAuth(broken, 600)
    assert auth.paired is False
    assert auth.expire() == []


@pytest.mark.parametrize("text", ["a", "!!!!!", base64.urlsafe_b64encode(bytes(31)).decode()])
def test_corrupt_key_file_is_not_paired(tmp_path, monkeypatch, text):
    h = ServerHarness(tmp_path, monkeypatch)
    monkeypatch.setattr(switches, "read_terminal_key", lambda _d: text)
    with h.client():
        assert h.features.auth.paired is False


def test_switch_off_closes_tabs_even_when_state_fails(tmp_path, monkeypatch):
    h = ServerHarness(tmp_path, monkeypatch)
    h.switch(terminal=True)
    key = h.key()
    with h.client() as client, connected(client) as phone:
        phone.unlock(key)
        phone.ok("terminal/open", cwd=str(h.root), cols=80, rows=24)

        def broken():
            raise ValueError("state failed")

        monkeypatch.setattr(h.features, "state", broken)
        h.switch()
        wait_for(lambda: h.features.terminals.tab_count == 0)


# ------------------------------------------------------------------- M3 git


@pytest.fixture
def repo(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    root, outside = base / "projects", base / "outside"
    app = root / "app"
    (app / "d").mkdir(parents=True)
    outside.mkdir()
    git(app, "init", "-q")
    (app / "d" / "a.txt").write_text("a\n")
    (app / "b.txt").write_text("b\n")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "x")
    (outside / "a.txt").write_text("OUTSIDE-TRACKED\n")
    (outside / "new.txt").write_text("OUTSIDE-UNTRACKED\n")
    return app, outside, FileContext(roots=(str(root),))


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_git_hides_content_outside_the_roots(repo):
    app, outside, ctx = repo
    os.rename(app / "d", app.parent / "d_old")
    junction(app / "d", outside)
    os.remove(app / "b.txt")
    os.link(outside / "new.txt", app / "b.txt")
    result = gitview.diff(GIT, str(app), ctx=ctx)
    assert "OUTSIDE" not in str(result)
    found = {f["path"]: f["blocked"] for f in result["files"]}
    assert found["d/a.txt"] == BLOCKED_OUTSIDE and found["b.txt"] == BLOCKED_HARD_LINK
    assert "d/new.txt" not in found  # a name from outside is not listed
    status = gitview.status(GIT, str(app), ctx=ctx)
    listed = {f["path"]: (f["additions"], f["deletions"]) for f in status["files"]}
    assert "d/new.txt" not in listed
    assert listed["d/a.txt"] == (0, 0) and listed["b.txt"] == (0, 0)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
@pytest.mark.parametrize("setting", ["diff.mnemonicPrefix", "diff.noprefix"])
def test_git_settings_of_the_repository_do_not_hide_the_real_path(repo, setting):
    app, outside, ctx = repo
    git(app, "config", setting, "true")
    os.remove(app / "b.txt")
    os.link(outside / "new.txt", app / "b.txt")
    result = gitview.diff(GIT, str(app), ctx=ctx)
    assert "OUTSIDE" not in str(result)
    assert {f["path"]: f["blocked"] for f in result["files"]}["b.txt"] == BLOCKED_HARD_LINK


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_git_refuses_a_patch_whose_file_is_not_there(repo):
    app, _, ctx = repo
    entry = {"path": "gone.txt", "oldPath": None, "status": "modified", "patch": "+x", "truncated": False}
    deleted = {**entry, "status": "deleted"}
    hidden, shown = gitview._hide_refused(str(app), [entry, deleted], ctx, on_disk=True)
    assert (hidden["patch"], hidden["blocked"]) == (None, BLOCKED_OUTSIDE)
    assert (shown["patch"], shown["blocked"]) == ("+x", None)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_git_judges_every_parent_folder(repo):
    app, _, ctx = repo
    (app / "credentials").mkdir()
    (app / "credentials" / "note.txt").write_text("CRED-DIR\n")
    assert "CRED-DIR" not in str(gitview.diff(GIT, str(app), ctx=ctx))
    git(app, "add", ".")
    assert "CRED-DIR" not in str(gitview.diff(GIT, str(app), ctx=ctx))
    git(app, "commit", "-q", "-m", "c")
    head = git(app, "rev-parse", "HEAD").strip()
    assert "CRED-DIR" not in str(gitview.diff(GIT, str(app), commit=head, ctx=ctx))


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_git_over_the_socket_hides_outside_content(tmp_path, monkeypatch):
    h = ServerHarness(tmp_path, monkeypatch)
    app = h.root / "app"
    app.mkdir()
    git(app, "init", "-q")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "o.txt").write_text("OUTSIDE-SECRET\n")
    os.link(outside / "o.txt", app / "hl.txt")
    with h.client() as client, connected(client) as phone:
        assert "OUTSIDE-SECRET" not in str(phone.ok("git/diff", path=str(app)))


# ------------------------------------------------------------------ M4 rules

COMMANDS = [
    "python -c \"from kumanda_bridge import switch_admin as a; a.turn_on(d,'terminal',by='x')\"",
    "python -c \"from kumanda_bridge import switches\"",
    "python -c \"import kumanda_bridge.checks\"",
    "cd kumanda_bridge && python -c \"open('terminal.key','w')\"",
    "python x.py --rotate kumanda_bridge",
    "python -m kumanda_desktop",
    "pythonw -m kumanda_desktop",
    "python -c \"from kumanda_desktop import app\"",
    "python kumanda_desktop/__main__.py",
    "start kumanda.exe",
]


@pytest.mark.parametrize("command", COMMANDS)
def test_bridge_setting_commands_are_never_auto(tmp_path, command):
    call = {"kind": "execute", "toolName": "Bash", "rawInput": {"command": command}}
    verdict = rules.evaluate(call, agent="claude", mode="all", cwd=str(tmp_path))
    assert (verdict.auto, verdict.rule) == (False, rules.NEVER_BRIDGE_FILES)


@pytest.mark.parametrize("name", ["switches.json", "checks.json", "token", "terminal.key"])
def test_editing_bridge_settings_is_refused_without_asking(tmp_path, name):
    data = tmp_path / ".data"
    data.mkdir()
    rule_set = rules.RuleSet.from_config((), (), (data,))
    call = {"toolCallId": "t", "kind": "edit", "rawInput": {"file_path": str(data / name)}}
    assert rules.refused({**call, "kind": "read"}, str(tmp_path), rule_set) is None
    store = Store(tmp_path / "p.db")
    sent = []
    broker = PermissionBroker(store, lambda *_a: None, sent.append, 0.2)
    broker.auto = lambda _s, tool_call, _e: rules.refused(tool_call, str(tmp_path), rule_set)
    decision = asyncio.run(broker.request("s", call))
    assert (decision.option_id, decision.decided_by, sent) == ("deny", "rule:bridge_files", [])
    store.close()


def test_session_refuses_a_settings_edit_over_the_socket(tmp_path, monkeypatch):
    h = ServerHarness(tmp_path, monkeypatch)
    with h.client() as client, connected(client) as phone:
        session = phone.ok("session/new", cwd=str(h.root))["sessionId"]
        call = {"toolCallId": "t", "toolName": "Edit", "kind": "edit",
                "rawInput": {"file_path": str(h.data / "switches.json")}}

        async def ask():
            return await h.bridge.manager.broker.request(session, call)

        decision = client.portal.start_task_soon(ask).result(5)
        assert decision.option_id == "deny"


# ------------------------------------------------------------ M5 stale writers


@pytest.mark.parametrize("how", ["rotate", "disconnect"])
def test_queued_write_of_a_dead_connection_does_not_land(tmp_path, monkeypatch, how):
    h = ServerHarness(tmp_path, monkeypatch, fake_writer=False)
    h.switch(write=True)
    gate, running = threading.Event(), []
    monkeypatch.setattr(files, "list_dir", lambda *_a: (running.append(1), gate.wait(10), {})[2])
    done = []
    real_write = files.write_text
    monkeypatch.setattr(files, "write_text", lambda *a: (done.append(1), real_write(*a))[1])
    target = h.root / "late.txt"
    with h.client() as client, connected(client) as phone:
        for i in range(4):  # every disk slot is busy
            phone.rpc(100 + i, "files/list", path=str(h.root))
        wait_for(lambda: len(running) == 4)
        phone.rpc(200, "files/write", path=str(target), text="x", encoding="utf-8", eol="lf", baseVersion=None)
        wait_for(lambda: any(r["action"] == "files/write" for r in h.audit()))
        if how == "rotate":
            h.bridge.token = "n" * 43
        else:
            h.features.connections.clear()
        gate.set()
        wait_for(lambda: any(r["action"] == "files/write" and r["result"] != "started" for r in h.audit()))
        assert not target.exists() and not done


# ------------------------------------------------------ N2 N3 N4 C8 C9 files


def swap_during_scan(monkeypatch, victim, outside):
    real, state = os.scandir, {"tried": False}

    def scan(path):
        if not state["tried"] and os.path.normcase(str(path)) == os.path.normcase(str(victim)):
            state["tried"] = True
            try:
                os.rename(victim, str(victim) + "_old")
                junction(victim, outside)
            except OSError:
                pass  # pinned
        return real(path)

    monkeypatch.setattr(files.os, "scandir", scan)
    return state


@pytest.mark.parametrize("operation", ["list", "search", "stat"])
def test_folder_cannot_be_swapped_under_a_scan(ws, monkeypatch, operation):
    root, outside, ctx = ws
    for i in range(3):
        (outside / f"MARKER{i}").write_text("")
    state = swap_during_scan(monkeypatch, root / "sub", outside)
    if operation == "list":
        result = str(files.list_dir(ctx, str(root / "sub")))
    elif operation == "search":
        result = str(files.search(ctx, str(root), "MARKER", "name"))
    else:
        result = str(files.stat(ctx, str(root / "sub")))
        assert "'items': 1" in result
    assert state["tried"] and "MARKER" not in result


def test_phone_text_write_needs_a_content_version(ws):
    root, _, ctx = ws
    target = root / "a.txt"
    target.write_bytes(b"AAAA")
    weak = files.stat(ctx, str(target))["version"]
    before = os.stat(target)
    target.write_bytes(b"BBBB")
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(files.FileChanged) as caught:
        files.write_text(ctx, str(target), "phone", "utf-8", "lf", weak)
    assert target.read_bytes() == b"BBBB"
    assert caught.value.version == "h:" + hashlib.sha256(b"BBBB").hexdigest()
    files.write_text(ctx, str(target), "phone", "utf-8", "lf", caught.value.version)
    assert target.read_bytes() == b"phone"


def test_a_root_replaced_by_a_link_is_refused(ws):
    root, outside, ctx = ws
    os.rename(root, str(root) + "_old")
    junction(root, outside)
    with pytest.raises(PathNotAllowed):
        files.read_text(ctx, str(root / "MARKER-outside.txt"))
    assert files.list_dir(ctx, None)["entries"][0]["blocked"] == BLOCKED_OUTSIDE
    with pytest.raises(PathNotAllowed):
        config.resolve_session_cwd(str(root), ctx.resolved_roots)


def test_temporary_file_removal_retries(tmp_path, monkeypatch):
    target = tmp_path / ".kumanda-x.bak"
    target.write_text("x")
    real, calls = os.unlink, []

    def busy_once(path):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError("scanner")
        real(path)

    monkeypatch.setattr(files.os, "unlink", busy_once)
    files._unlink_quiet(target)
    assert not target.exists()


def test_list_does_no_work_for_entries_it_drops(ws, monkeypatch):
    root, _, ctx = ws
    for i in range(8):
        (root / f"f{i}").write_text("")
    monkeypatch.setattr(files, "MAX_LIST_ENTRIES", 3)
    described = []
    real = files._describe_child
    monkeypatch.setattr(files, "_describe_child", lambda e, p, c: (described.append(e.name), real(e, p, c))[1])
    result = files.list_dir(ctx, str(root))
    assert result["truncated"] and len(described) == 3
    assert [e["name"] for e in result["entries"]] == ["sub", "f0", "f1"]


def test_deeply_nested_switches_file_is_off_not_an_error(tmp_path):
    (tmp_path / "switches.json").write_bytes(b"[" * 4000)
    assert switches.load(tmp_path) == switches.Switches()


@pytest.mark.parametrize("spelling", ["{0}::$DATA", "\\\\?\\{0}", "//./{0}"])
def test_settings_are_refused_through_unusual_paths(tmp_path, spelling):
    raw = spelling.format(tmp_path / "switches.json")
    for key in ("file_path", "destination", "uri", "filename"):
        verdict = rules.refused({"kind": "edit", "rawInput": {key: raw}}, str(tmp_path))
        assert verdict is not None and verdict.deny
    other = {"kind": "edit", "rawInput": {"file_path": raw.replace("switches", "my-switches")}}
    assert rules.refused(other, str(tmp_path)) is None


def test_a_damaged_checks_file_reads_as_empty(tmp_path):
    (tmp_path / checks.CHECKS_FILE_NAME).write_text("[" * 60_000, encoding="utf-8")
    assert checks.load(tmp_path) == {}
