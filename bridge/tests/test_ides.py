import os
import subprocess
from pathlib import Path

import pytest

from kumanda_bridge.config import PathNotAllowed
from kumanda_bridge.ides import CREATE_BREAKAWAY_FROM_JOB, Ide, IdeNotAvailable, find_ides, open_in_ide


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_finds_known_ides_in_fixed_places(tmp_path):
    local, program_files = tmp_path / "Local", tmp_path / "PF"
    code = touch(local / "Programs/Microsoft VS Code/Code.exe")
    cursor = touch(program_files / "Cursor/Cursor.exe")
    touch(local / "Programs/Antigravity/Antigravity.exe")  # the desktop app, not the IDE
    found = find_ides({"LOCALAPPDATA": str(local), "ProgramFiles": str(program_files)})
    assert found == [Ide("vscode", "VS Code", str(code)), Ide("cursor", "Cursor", str(cursor))]
    assert found[0].to_json() == {"id": "vscode", "title": "VS Code"}
    assert find_ides({}) == []


class Recorder:
    def __init__(self, fail_breakaway=False):
        self.calls = []
        self.fail_breakaway = fail_breakaway

    def __call__(self, argv, **options):
        self.calls.append((argv, options))
        if self.fail_breakaway and options.get("creationflags", 0) & CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("access denied")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "projects"
    (root / "app").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    return root


IDES = [Ide("vscode", "VS Code", r"C:\VS Code\Code.exe")]


def test_opens_an_allowed_folder_as_a_detached_process(project):
    popen = Recorder()
    result = open_in_ide(str(project / "app"), "vscode", roots=[str(project)], ides=IDES, popen=popen,
                         env={"PATH": "x", "ELECTRON_RUN_AS_NODE": "1"})
    real = os.path.realpath(project / "app")
    assert result == {"ide": "vscode", "path": real}
    [(argv, options)] = popen.calls
    assert argv == [r"C:\VS Code\Code.exe", real]
    assert "shell" not in options and options["stdin"] == subprocess.DEVNULL
    assert options["env"] == {"PATH": "x"}
    if os.name == "nt":
        assert options["creationflags"] & CREATE_BREAKAWAY_FROM_JOB


@pytest.mark.skipif(os.name != "nt", reason="job breakaway is Windows-only")
def test_falls_back_when_the_job_forbids_breaking_away(project):
    popen = Recorder(fail_breakaway=True)
    open_in_ide(str(project), "vscode", roots=[str(project)], ides=IDES, popen=popen, env={})
    assert len(popen.calls) == 2
    assert not popen.calls[1][1]["creationflags"] & CREATE_BREAKAWAY_FROM_JOB


@pytest.mark.parametrize("path", ["outside", "..", "relative", ""])
def test_refuses_folders_outside_the_roots(project, path):
    target = str(project.parent / path) if path in ("outside", "..") else path
    popen = Recorder()
    with pytest.raises(PathNotAllowed):
        open_in_ide(target, "vscode", roots=[str(project)], ides=IDES, popen=popen)
    assert popen.calls == []


@pytest.mark.parametrize("ide", ["cursor", None, "C:/Windows/System32/cmd.exe"])
def test_refuses_ides_that_were_not_found(project, ide):
    popen = Recorder()
    with pytest.raises(IdeNotAvailable):
        open_in_ide(str(project), ide, roots=[str(project)], ides=IDES, popen=popen)
    assert popen.calls == []
