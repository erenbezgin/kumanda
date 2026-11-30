"""Where end-to-end tests put their throwaway project folders.

Not %TEMP%: the bridge refuses temporary folders as allowed roots, because
agy writes files there without asking (FINDINGS.md §5), so a test there
would neither start nor test agy's approvals. Not the user's profile
either. The default is ``C:\\kumanda-tmp``; each run gets a fresh
``kumanda-<name>-<random>`` folder inside it that is deleted at the end,
and the base folder too once it is empty. Set ``KUMANDA_TEST_ROOT`` to use
another place.

Folders opened in an IDE during a test (``ide/open``) are closed again by
window title, which contains the run folder's unique name.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

DEFAULT_ROOT = Path("C:/kumanda-tmp") if os.name == "nt" else Path("/var/tmp/kumanda-tmp")


def test_root() -> Path:
    root = Path(os.environ.get("KUMANDA_TEST_ROOT") or DEFAULT_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    return root


def run_suffix(folder: Path) -> str:
    """The random part of a run folder's name; put it in project names an IDE may open."""
    return folder.name.rsplit("-", 1)[-1]


def new_run_folder(name: str) -> Path:
    """A fresh, empty folder for one test run, e.g. C:\\kumanda-tmp\\kumanda-smoke-k3j9x2."""
    return Path(tempfile.mkdtemp(prefix=f"kumanda-{name}-", dir=test_root()))


def close_ide_windows(folder: Path) -> list[str]:
    """Close IDE windows whose title names ``folder`` or a folder inside it named with its suffix."""
    if os.name != "nt":
        return []
    from windows import close_windows, windows

    # Only names carrying this run's random suffix: never a window of the user's own projects.
    suffix = folder.name.rsplit("-", 1)[-1]
    closed: list[str] = []
    names = {folder.name} | {p.name for p in folder.rglob("*") if p.is_dir() and suffix in p.name}
    for name in sorted(names):
        if any(name.lower() in title.lower() for _, title in windows(name)):
            closed += close_windows(name)
    return closed


def remove_run_folder(folder: Path) -> bool:
    """Close IDE windows on it, delete it, and the base folder if nothing else is left there."""
    close_ide_windows(folder)

    def writable_then_retry(function, path, _error):
        # git keeps its object files read-only; Windows will not delete those as they are.
        os.chmod(path, stat.S_IWRITE)
        function(path)

    for _ in range(20):  # an IDE or browser may hold files for a moment after closing
        try:
            shutil.rmtree(folder, onerror=writable_then_retry)
        except OSError:
            pass
        if not folder.exists():
            break
        time.sleep(0.5)
    base = folder.parent
    try:
        base.rmdir()  # only when empty
    except OSError:
        pass
    return not folder.exists()
