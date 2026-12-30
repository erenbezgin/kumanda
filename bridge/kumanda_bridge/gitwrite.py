"""The git changes the phone can make: commit chosen files, and a separate worktree for an agent.

On top of the rules in ``gitview`` (allowed_roots, no shell, validated input):

- the server lets these run only while the PC-side "files write" switch is on;
- a commit takes exactly the files the phone names, each judged by the file
  policy: one secret file refuses the whole commit;
- **no repository hook ever runs from here.** Hook scripts can live in the
  working tree, where the phone may edit files, so running them would be a
  terminal without the terminal switch. A repository that has commit hooks is
  refused rather than committed with its checks skipped in silence;
- nothing is pushed, amended, reset or forced.

All functions are blocking; the server calls them in a worker thread.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Sequence
from typing import Any

from . import filepolicy, gitview
from .config import PathNotAllowed
from .files import FileChanged
from .filepolicy import Blocked, FileContext
from .gitview import GitError, run_git

COMMIT_TIMEOUT_SECONDS = 60.0
WORKTREE_TIMEOUT_SECONDS = 180.0
MAX_MESSAGE_CHARS = 10_000
MAX_COMMIT_FILES = 1000
WORKTREE_DIR = ".kumanda"
BRANCH_PREFIX = "kumanda/"

_NO_HOOKS = ("-c", f"core.hooksPath={os.devnull}", "-c", "gc.auto=0", "-c", "maintenance.auto=false")
_COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-index-change",
                 "reference-transaction")


def _moved_on() -> FileChanged:
    return FileChanged("changed", message="Proje bu arada değişti; listeyi yenileyip tekrar seç")


def _message(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("commit mesajı boş olamaz")
    if len(value) > MAX_MESSAGE_CHARS or "\0" in value:
        raise ValueError("commit mesajı geçersiz")
    return value.strip()


def _hooks(git: str, root: str) -> list[str]:
    """Hooks of this repository that a normal commit would run."""
    out, _ = run_git(git, ["rev-parse", "--git-path", "hooks"], root)
    folder = os.path.join(root, out.decode("utf-8", errors="replace").strip())
    found = [name for name in _COMMIT_HOOKS if os.path.isfile(os.path.join(folder, name))]
    try:  # hooks can also be plain configuration
        configured, _ = run_git(git, ["config", "--name-only", "--get-regexp", r"^hook\."], root)
    except GitError:  # exit code 1: there are none
        configured = b""
    return found + configured.decode("utf-8", errors="replace").split()


def commit(git: str, root: str, *, files: object, message: object, head: object,
           ctx: FileContext) -> dict[str, Any]:
    """Commit exactly ``files`` (paths as ``git/status`` gave them) on top of ``head``."""
    text = _message(message)
    if not isinstance(files, list) or not files or len(files) > MAX_COMMIT_FILES:
        raise ValueError(f"files 1-{MAX_COMMIT_FILES} dosyalık bir liste olmalı")
    if head is not None and not isinstance(head, str):
        raise ValueError("head bir metin ya da null olmalı")
    chosen = [gitview.check_file(root, f) for f in files]
    if None in chosen:
        raise ValueError("files boş ad içeremez")

    now = gitview.status(git, root, ctx=ctx)
    if (now["head"] or "") != (head or "")[:12]:  # someone committed since the phone looked
        raise _moved_on()
    changed = {entry["path"]: entry for entry in now["files"]}
    paths, untracked = [], []
    for name in dict.fromkeys(chosen):
        entry = changed.get(name)
        if entry is None:
            raise _moved_on()
        if entry["kind"] == "conflicted":
            raise GitError(f"çakışma çözülmemiş: {name}")
        for path in (entry["path"], entry["oldPath"]):
            if path is None:
                continue
            reason = gitview._blocked(root, path, ctx)
            if reason == filepolicy.BLOCKED_OUTSIDE:
                raise PathNotAllowed(f"{path}: {filepolicy.BLOCKED_MESSAGES[reason]}")
            if reason:
                raise Blocked(reason, f"{path}: {filepolicy.BLOCKED_MESSAGES.get(reason, reason)}")
            paths.append(path)
        if entry["kind"] == "untracked":
            untracked.append(name)
    if _hooks(git, root):
        raise GitError("Bu projede commit sırasında çalışan betikler (hook) var. Güvenlik için telefondan "
                       "çalıştırılmaz; commit'i ajana yaptır ya da bilgisayardan yap.")

    from_stdin = ["--pathspec-from-file=-", "--pathspec-file-nul"]
    prefix = [*_NO_HOOKS, "--literal-pathspecs"]
    if untracked:
        run_git(git, [*prefix, "add", *from_stdin], root, stdin=_names(untracked))
    try:
        run_git(git, [*prefix, "commit", "--quiet", "--only", f"--message={text}", *from_stdin], root,
                stdin=_names(paths), timeout=COMMIT_TIMEOUT_SECONDS)
    except GitError as e:
        if untracked:  # leave the index as it was
            try:
                run_git(git, [*prefix, "reset", "--quiet", *from_stdin], root, stdin=_names(untracked))
            except GitError:
                pass
        if "tell me who you are" in str(e) or "identity unknown" in str(e):
            raise GitError("Bilgisayardaki git'te ad ve e-posta ayarlı değil (user.name, user.email)") from e
        raise
    return {"root": root, "commit": gitview.log(git, root, limit=1)["commits"][0]}


def _names(paths: Sequence[str]) -> bytes:
    return b"".join(os.fsencode(p) + b"\0" for p in paths)


# ---------------------------------------------------------------- worktrees


def _slug(name: object) -> str:
    if name is not None and not isinstance(name, str):
        raise ValueError("name bir metin olmalı")
    ascii_name = (name or "").translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:32].strip("-")
    return f"{slug or 'is'}-{secrets.token_hex(2)}"


def _worktree_home(root: str) -> str:
    """``<repo>/.kumanda``, which ignores itself: nothing in the repository's own files changes."""
    home = os.path.join(root, WORKTREE_DIR)
    os.makedirs(home, exist_ok=True)
    if os.path.normcase(os.path.realpath(home)) != os.path.normcase(home):
        raise PathNotAllowed(f"{WORKTREE_DIR} başka bir yere bağlı")
    ignore = os.path.join(home, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8", newline="\n") as f:
            f.write("*\n")
    return home


def add_worktree(git: str, root: str, name: object = None) -> dict[str, Any]:
    """A second working copy of HEAD on its own new branch. Uncommitted changes stay behind."""
    slug = _slug(name)
    if not gitview._has_head(git, root):
        raise GitError("Projede henüz commit yok; ayrı kopya için önce bir commit gerekir.")
    if os.path.basename(os.path.dirname(root)) == WORKTREE_DIR:
        raise GitError("Burası zaten ayrı bir kopya.")
    path = os.path.join(_worktree_home(root), slug)
    branch = BRANCH_PREFIX + slug
    run_git(git, [*_NO_HOOKS, "worktree", "add", "--quiet", "-b", branch, path, "HEAD"], root,
            timeout=WORKTREE_TIMEOUT_SECONDS)
    return {"path": path, "branch": branch, "root": root}


def remove_worktree(git: str, worktree: str) -> dict[str, Any]:
    """Remove a copy made by ``add_worktree``. git itself refuses while it has uncommitted work;
    the branch and its commits stay."""
    home, _slug_name = os.path.split(worktree)
    main = os.path.dirname(home)
    if os.path.basename(home) != WORKTREE_DIR or not os.path.isfile(os.path.join(worktree, ".git")):
        raise ValueError("bu klasör kumanda'nın açtığı ayrı bir kopya değil")
    if not gitview.status(git, worktree)["clean"]:
        raise GitError("Bu kopyada commit edilmemiş değişiklik var; önce commit et.")
    run_git(git, [*_NO_HOOKS, "worktree", "remove", worktree], main, timeout=WORKTREE_TIMEOUT_SECONDS)
    return {"root": main}
