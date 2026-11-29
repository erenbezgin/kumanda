import os
import subprocess
import sys
import time

import pytest

from kumanda_bridge.proctree import ProcessTree, is_process_alive

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows job objects")

# The venv's python.exe is a launcher that re-spawns the base interpreter, so
# use the real interpreter to keep the tree predictable (stdlib only).
PYTHON = getattr(sys, "_base_executable", sys.executable)

# Waits for a line on stdin, then starts a grandchild and prints its pid.
PARENT_SCRIPT = (
    "import subprocess, sys, time\n"
    "sys.stdin.readline()\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(120)\n"
)


def spawn_parent():
    return subprocess.Popen(
        [PYTHON, "-c", PARENT_SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )


def start_child(parent):
    parent.stdin.write("go\n")
    parent.stdin.flush()
    return int(parent.stdout.readline())


def wait_dead(pid, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_process_alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_job_kills_children_spawned_after_attach():
    parent = spawn_parent()
    tree = ProcessTree(parent.pid)
    try:
        assert tree.has_job
        child_pid = start_child(parent)
        assert is_process_alive(child_pid)
        tree.kill()
        parent.wait(timeout=10)
        assert wait_dead(child_pid)
    finally:
        tree.kill()
        parent.kill()


def test_job_still_kills_orphans_after_the_root_exits():
    parent = spawn_parent()
    tree = ProcessTree(parent.pid)
    try:
        child_pid = start_child(parent)
        parent.kill()  # like the SDK terminating claude.exe on disconnect
        parent.wait(timeout=10)
        assert is_process_alive(child_pid)  # orphan survives on its own...
        tree.kill()
        assert wait_dead(child_pid)  # ...but not the job
    finally:
        tree.kill()


def test_fallback_without_job_uses_taskkill_tree():
    parent = spawn_parent()
    tree = ProcessTree(parent.pid, use_job=False)
    try:
        assert not tree.has_job
        child_pid = start_child(parent)
        tree.kill()
        parent.wait(timeout=10)
        assert wait_dead(child_pid)
    finally:
        parent.kill()
