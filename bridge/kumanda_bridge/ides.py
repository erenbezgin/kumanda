"""IDEs on this PC that can open a project folder (the ``ide/open`` extension).

Only fixed, known install locations are looked at, and only the IDE's own
executable is started, with the folder as its single argument: no shell, no
``.cmd`` wrapper, no user-supplied program. The folder must be inside
``allowed_roots``. The IDE runs as a detached process so it outlives the
bridge and is never part of an agent's job object.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import resolve_session_cwd

log = logging.getLogger(__name__)

VSCODE = "vscode"
ANTIGRAVITY_IDE = "antigravity"
CURSOR = "cursor"

# (id, title, [(base env var, relative path), ...]) in the order they are shown.
KNOWN_IDES: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    (VSCODE, "VS Code", (
        ("LOCALAPPDATA", r"Programs\Microsoft VS Code\Code.exe"),
        ("ProgramFiles", r"Microsoft VS Code\Code.exe"),
    )),
    (ANTIGRAVITY_IDE, "Antigravity IDE", (
        ("LOCALAPPDATA", r"Programs\Antigravity IDE\Antigravity IDE.exe"),
        ("ProgramFiles", r"Antigravity IDE\Antigravity IDE.exe"),
    )),
    (CURSOR, "Cursor", (
        ("LOCALAPPDATA", r"Programs\cursor\Cursor.exe"),
        ("ProgramFiles", r"Cursor\Cursor.exe"),
    )),
)

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
# Set by VS Code's own terminals; would make Code.exe start as plain Node.
_DROPPED_ENV = ("ELECTRON_RUN_AS_NODE", "ELECTRON_NO_ATTACH_CONSOLE")


class IdeNotAvailable(LookupError):
    """The requested IDE is not one the bridge found on this PC."""


@dataclass(frozen=True)
class Ide:
    id: str
    title: str
    exe: str  # not sent to clients

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title}


def find_ides(env: Mapping[str, str] | None = None) -> list[Ide]:
    env = os.environ if env is None else env
    found: list[Ide] = []
    for ide_id, title, locations in KNOWN_IDES:
        for base, relative in locations:
            root = env.get(base)
            if not root:
                continue
            exe = Path(root) / relative
            if exe.is_file():
                found.append(Ide(ide_id, title, str(exe)))
                break
    return found


Popen = Callable[..., Any]


def open_in_ide(
    path: object,
    ide_id: object,
    *,
    roots: Sequence[str],
    ides: Sequence[Ide],
    popen: Popen = subprocess.Popen,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Open an allowed folder in one of the found IDEs; returns ``{ide, path}``."""
    real = resolve_session_cwd(path, roots)  # raises PathNotAllowed
    ide = next((i for i in ides if i.id == ide_id), None)
    if ide is None:
        raise IdeNotAvailable(f"IDE bulunamadı: {ide_id!r}")
    child_env = {k: v for k, v in (os.environ if env is None else env).items() if k not in _DROPPED_ENV}
    options: dict[str, Any] = {
        "cwd": real,
        "env": child_env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            popen([ide.exe, real], creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **options)
        except PermissionError:  # the bridge runs in a job that forbids breaking away
            popen([ide.exe, real], creationflags=flags, **options)
    else:
        popen([ide.exe, real], start_new_session=True, **options)
    log.info("opened %s in %s", real, ide.title)
    return {"ide": ide.id, "path": real}
