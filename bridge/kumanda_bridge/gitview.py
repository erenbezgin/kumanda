"""Read-only git views for the app's "Changes" tab: ``git/status``, ``git/log``, ``git/diff``.

Safety:

- only repositories inside ``allowed_roots``: the requested folder must be
  allowed and so must the repository's top level (a repo that starts above
  an allowed root is refused, it would show files outside it);
- git runs from an argument list, never through a shell; user input only
  reaches it as a validated commit hash or a ``:(literal)`` pathspec after
  ``--``;
- no external diff, textconv, fsmonitor or pager, no optional locks, no credential
  prompts; a clean filter in the repository's own git config can still run, as it
  does for any git command on the PC;
- the file policy of the file API applies per file (secret names on the file or a
  parent folder, final path, hard links): a refused file is listed by name, but
  its content is never read or sent (``blocked: <reason>``); untracked names that
  resolve outside allowed_roots are left out altogether;
- output is capped (raw bytes, per file and in total) and marked truncated.

All functions are blocking; the server calls them in a worker thread.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from . import filepolicy, winfs
from .config import PathNotAllowed, is_path_allowed, resolve_session_cwd
from .filepolicy import Blocked, FileContext
from .rules import NEVER_SECRET, is_secret

GIT_TIMEOUT_SECONDS = 20.0
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_STATUS_FILES = 1000
LOG_DEFAULT_LIMIT = 50
LOG_MAX_LIMIT = 200
MAX_FILE_PATCH_CHARS = 64_000
MAX_FILE_PATCH_LINES = 2_000
MAX_DIFF_CHARS = 600_000
MAX_UNTRACKED_DIFF_FILES = 50
MAX_UNTRACKED_FILE_BYTES = 256 * 1024
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's well-known empty tree

_SAFE_CONFIG = (
    "-c", "core.quotepath=false",
    "-c", "core.fsmonitor=false",
    "-c", "core.pager=cat",
    "-c", "color.ui=never",
    "-c", "diff.external=",
    "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.noprefix=false",
)
_COMMIT = re.compile(r"[0-9a-fA-F]{4,64}")
CREATE_NO_WINDOW = 0x08000000


class GitError(RuntimeError):
    """git failed or is missing."""


class NotARepository(GitError):
    """The folder is not inside a git repository."""


def find_git() -> str | None:
    return shutil.which("git")


# ------------------------------------------------------------------ running


def run_git(git: str, args: Sequence[str], cwd: str, *, timeout: float = GIT_TIMEOUT_SECONDS,
            max_bytes: int = MAX_OUTPUT_BYTES, stdin: bytes | None = None) -> tuple[bytes, bool]:
    """Run ``git <safe config> <args>`` in ``cwd``; returns ``(stdout, truncated)``.

    ``stdin`` is for path lists, which git reads whole before it writes anything.
    """
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat", "PAGER": "cat"})
    env.pop("GIT_EXTERNAL_DIFF", None)
    try:
        proc = subprocess.Popen(
            [git, *_SAFE_CONFIG, *args], cwd=cwd, env=env, 
            stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as e:
        raise GitError(f"git çalıştırılamadı: {e}") from e
    stderr: list[bytes] = []
    reader = threading.Thread(target=lambda: stderr.append(proc.stderr.read() if proc.stderr else b""), daemon=True)
    reader.start()
    if stdin is not None and proc.stdin is not None:
        with contextlib.suppress(OSError):  # git ended early; its exit code tells why
            proc.stdin.write(stdin)
        with contextlib.suppress(OSError):
            proc.stdin.close()
    chunks: list[bytes] = []
    size, truncated = 0, False
    deadline = time.monotonic() + timeout
    assert proc.stdout is not None
    try:
        while True:
            if time.monotonic() > deadline:
                proc.kill()
                raise GitError("git zaman aşımına uğradı")
            chunk = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(65536)
            if not chunk:
                break
            if size + len(chunk) > max_bytes:
                chunks.append(chunk[: max_bytes - size])
                truncated = True
                proc.kill()
                break
            chunks.append(chunk)
            size += len(chunk)
        proc.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as e:
        proc.kill()
        raise GitError("git zaman aşımına uğradı") from e
    finally:
        proc.stdout.close()
        reader.join(timeout=2)
    if proc.returncode != 0 and not truncated:
        message = (stderr[0] if stderr else b"").decode("utf-8", errors="replace").strip()
        raise GitError(message.splitlines()[0] if message else f"git {args[0]} failed ({proc.returncode})")
    return b"".join(chunks), truncated


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def repo_root(git: str, path: object, roots: Sequence[str]) -> str:
    """The real top level of the repository at ``path``; both must be inside ``roots``."""
    real = resolve_session_cwd(path, roots)  # raises PathNotAllowed
    try:
        out, _ = run_git(git, ["rev-parse", "--show-toplevel"], real)
    except GitError as e:
        raise NotARepository(f"git deposu değil: {real}") from e
    top = os.path.realpath(_text(out).strip())
    if not is_path_allowed(top, roots):
        raise PathNotAllowed(f"deponun kökü izinli kökler (allowed_roots) dışında: {top}")
    return top


def _has_head(git: str, root: str) -> bool:
    try:
        run_git(git, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], root)
        return True
    except GitError:
        return False


def _unquote(path: str) -> str:
    """Undo git's C-style quoting of unusual paths ("a\\"b" -> a"b)."""
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        inner = path[1:-1]
        return re.sub(r'\\(["\\])', r"\1", inner).replace("\\t", "\t").replace("\\n", "\n")
    return path


# ------------------------------------------------------------------- status

_KINDS = {"A": "added", "D": "deleted", "R": "renamed", "C": "copied", "T": "typechange", "M": "modified"}


def _kind(index: str, worktree: str) -> str:
    for code in (worktree, index):
        if code in _KINDS:
            return _KINDS[code]
    return "modified"


def parse_status(data: str) -> dict[str, Any]:
    """``git status --porcelain=v2 --branch -z`` → branch info and file entries."""
    info: dict[str, Any] = {"branch": None, "head": None, "upstream": None, "ahead": 0, "behind": 0}
    files: list[dict[str, Any]] = []
    tokens = data.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        if token.startswith("# "):
            key, _, value = token[2:].partition(" ")
            if key == "branch.oid":
                info["head"] = None if value == "(initial)" else value
            elif key == "branch.head":
                info["branch"] = None if value == "(detached)" else value
            elif key == "branch.upstream":
                info["upstream"] = value
            elif key == "branch.ab":
                for part in value.split():
                    if part.startswith("+"):
                        info["ahead"] = int(part[1:] or 0)
                    elif part.startswith("-"):
                        info["behind"] = int(part[1:] or 0)
            continue
        kind = token[0]
        if kind == "1":
            fields = token.split(" ", 8)
            xy, path = fields[1], fields[8]
            files.append({"path": path, "oldPath": None, "index": xy[0], "worktree": xy[1], "kind": _kind(*xy)})
        elif kind == "2":
            fields = token.split(" ", 9)
            xy, path = fields[1], fields[9]
            old = tokens[i] if i < len(tokens) else None
            i += 1
            files.append({"path": path, "oldPath": old, "index": xy[0], "worktree": xy[1], "kind": _kind(*xy)})
        elif kind == "u":
            fields = token.split(" ", 10)
            files.append({"path": fields[10], "oldPath": None, "index": fields[1][0], "worktree": fields[1][1],
                          "kind": "conflicted"})
        elif kind == "?":
            files.append({"path": token[2:], "oldPath": None, "index": "?", "worktree": "?", "kind": "untracked"})
    info["files"] = files
    return info


def parse_numstat_z(data: str) -> dict[str, tuple[int | None, int | None]]:
    """``--numstat -z`` → ``{path: (added, deleted)}``; ``None`` counts mean binary."""
    counts: dict[str, tuple[int | None, int | None]] = {}
    tokens = data.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        parts = token.split("\t", 2)
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        if path == "":  # rename: old and new path follow
            i += 1  # old path
            path = tokens[i] if i < len(tokens) else ""
            i += 1
        counts[path] = (None if added == "-" else int(added), None if deleted == "-" else int(deleted))
    return counts


def _full(root: str, path: str) -> str:
    return os.path.normpath(os.path.join(root, path))


def _blocked(root: str, path: str, ctx: FileContext) -> str | None:
    """Why the content of repository file ``path`` must stay on the PC, or None.

    The name and every parent folder are judged, then, for what is on disk, the
    final path (junctions, links) and every hard-link name.
    """
    full = _full(root, path)
    try:
        filepolicy.judge(full, ctx.resolved_roots, ctx.protected)
        with filepolicy.open_checked(full, ctx, access=winfs.FILE_READ_ATTRIBUTES):
            pass
    except PathNotAllowed:
        return filepolicy.BLOCKED_OUTSIDE
    except Blocked as e:
        return e.reason
    except FileNotFoundError:  # deleted: only the name was there to judge
        return None
    except OSError:
        return filepolicy.BLOCKED_OUTSIDE
    return NEVER_SECRET if is_secret(path) else None


def _listed_outside(root: str, path: str, ctx: FileContext) -> bool:
    """An untracked name found through a folder that leads outside the roots."""
    parent = os.path.realpath(os.path.dirname(_full(root, path)))
    return not filepolicy.is_inside_roots(parent, ctx.resolved_roots)


def _read_untracked(root: str, path: str, ctx: FileContext) -> str | None:
    """A small untracked text file's content; None if refused, binary, large, a link or unreadable."""
    full = _full(root, path)
    try:
        if os.path.islink(full):
            return None
        with filepolicy.open_checked(full, ctx) as checked:
            if checked.is_dir or checked.size > MAX_UNTRACKED_FILE_BYTES:
                return None
            data = checked.handle.read(MAX_UNTRACKED_FILE_BYTES + 1)
    except (OSError, PathNotAllowed, Blocked):
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def status(git: str, root: str, *, ctx: FileContext | None = None) -> dict[str, Any]:
    ctx = ctx or FileContext(roots=(root,))
    out, _ = run_git(git, ["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"], root)
    info = parse_status(_text(out))
    base = "HEAD" if info["head"] else EMPTY_TREE
    numstat, _ = run_git(git, ["diff", "--numstat", "-z", "--find-renames", "--no-ext-diff", "--no-textconv",
                               base, "--"], root)
    counts = parse_numstat_z(_text(numstat))
    files = [e for e in info["files"]
             if e["kind"] != "untracked" or not _listed_outside(root, e["path"], ctx)]
    for entry in files[:MAX_STATUS_FILES]:
        added, deleted = counts.get(entry["path"], (0, 0))
        if _is_hidden(entry["path"], entry["oldPath"]) or any(
                _blocked(root, p, ctx) for p in (entry["path"], entry["oldPath"]) if p):
            added, deleted = 0, 0  # not even the line counts of a refused file
        elif entry["kind"] == "untracked":
            content = _read_untracked(root, entry["path"], ctx)
            added, deleted = (None, None) if content is None else (len(content.splitlines()), 0)
        entry["additions"], entry["deletions"] = added or 0, deleted or 0
        entry["binary"] = added is None
    return {
        "root": root,
        "branch": info["branch"],
        "detached": info["branch"] is None and info["head"] is not None,
        "head": info["head"][:12] if info["head"] else None,
        "upstream": info["upstream"],
        "ahead": info["ahead"],
        "behind": info["behind"],
        "files": files[:MAX_STATUS_FILES],
        "truncated": len(files) > MAX_STATUS_FILES,
        "clean": not files,
    }


# ---------------------------------------------------------------------- log

_LOG_FORMAT = "%x1e%H%x1f%h%x1f%an%x1f%aI%x1f%cI%x1f%P%x1f%s"


def parse_log(data: str) -> list[dict[str, Any]]:
    commits = []
    for record in data.split("\x1e"):
        if not record.strip():
            continue
        header, _, rest = record.partition("\n")
        fields = header.split("\x1f")
        if len(fields) < 7:
            continue
        files = additions = deletions = 0
        for line in rest.splitlines():
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            files += 1
            additions += int(parts[0]) if parts[0].isdigit() else 0
            deletions += int(parts[1]) if parts[1].isdigit() else 0
        commits.append({
            "hash": fields[0], "shortHash": fields[1], "author": fields[2], "authoredAt": fields[3],
            "committedAt": fields[4], "parents": fields[5].split(), "subject": fields[6],
            "files": files, "additions": additions, "deletions": deletions,
        })
    return commits


def log(git: str, root: str, *, limit: int = LOG_DEFAULT_LIMIT, skip: int = 0) -> dict[str, Any]:
    if not _has_head(git, root):
        return {"root": root, "commits": [], "hasMore": False}
    out, _ = run_git(git, ["log", f"--max-count={limit + 1}", f"--skip={skip}", "--numstat", "--find-renames",
                           "--diff-merges=first-parent", "--no-ext-diff", "--no-textconv", f"--format={_LOG_FORMAT}",
                           "HEAD", "--"], root)
    commits = parse_log(_text(out))
    return {"root": root, "commits": commits[:limit], "hasMore": len(commits) > limit}


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def mark_sessions(commits: list[dict[str, Any]], sessions: Sequence[Mapping[str, Any]], root: str,
                  now: datetime | None = None) -> None:
    """Add ``sessions: [{sessionId, agent}]`` to commits made while a session in this repo was open.

    A session counts when its folder is the repository or inside it and the
    commit time falls between the session's start and end (or now).
    """
    now = now or datetime.now(timezone.utc)
    windows = []
    for session in sessions:
        cwd, start = session.get("cwd"), _parse_time(session.get("created_at"))
        if not isinstance(cwd, str) or start is None or not is_path_allowed(cwd, [root]):
            continue
        # Commit times have whole seconds; a commit in the session's first second counts.
        windows.append((start.replace(microsecond=0), _parse_time(session.get("closed_at")) or now, session))
    for commit in commits:
        at = _parse_time(commit.get("committedAt"))
        commit["sessions"] = [] if at is None else [
            {"sessionId": session["id"], "agent": session["agent"]}
            for start, end, session in windows if start <= at <= end
        ]


# --------------------------------------------------------------------- diff


def check_commit(commit: object) -> str:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise ValueError("commit must be a hex commit hash")
    return commit


def check_file(root: str, file: object) -> str | None:
    """A path relative to the repository that stays inside it, or None."""
    if file is None or file == "":
        return None
    if not isinstance(file, str) or "\0" in file or os.path.isabs(file) or file.startswith(("/", "\\")):
        raise ValueError("file must be a path relative to the repository")
    full = os.path.normpath(os.path.join(root, file))
    if not is_path_allowed(full, [root]):
        raise ValueError("file is outside the repository")
    return file.replace("\\", "/")


def _diff_path(header: str) -> tuple[str | None, str | None]:
    # "diff --git a/x b/y" (fallback when there are no ---/+++ lines, e.g. binary or mode-only)
    body = header[len("diff --git "):]
    if body.startswith('"'):
        return None, None
    split = body.rfind(" b/")
    if not body.startswith("a/") or split < 0:
        return None, None
    return body[2:split], body[split + 3:]


def parse_patch(text: str) -> tuple[list[dict[str, Any]], bool]:
    """A unified diff → per-file entries with counts and (capped) hunk text."""
    files: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    hunk_lines: list[str] = []
    in_hunks = False
    total_chars = 0
    truncated_any = False

    def finish() -> None:
        nonlocal total_chars, truncated_any
        if current is None:
            return
        lines = hunk_lines
        truncated = False
        if len(lines) > MAX_FILE_PATCH_LINES:
            lines, truncated = lines[:MAX_FILE_PATCH_LINES], True
        patch = "\n".join(lines)
        if len(patch) > MAX_FILE_PATCH_CHARS:
            patch, truncated = patch[:MAX_FILE_PATCH_CHARS], True
        if total_chars + len(patch) > MAX_DIFF_CHARS:
            patch, truncated = None, True
        else:
            total_chars += len(patch)
        current["patch"] = patch
        current["truncated"] = truncated
        truncated_any = truncated_any or truncated
        files.append(current)

    for line in (text[:-1] if text.endswith("\n") else text).split("\n"):
        if line.startswith("diff --git "):
            finish()
            old, new = _diff_path(line)
            current = {"path": new, "oldPath": old, "status": "modified", "additions": 0, "deletions": 0,
                       "binary": False}
            hunk_lines, in_hunks = [], False
            continue
        if current is None:
            continue
        if not in_hunks:
            if line.startswith("@@"):
                in_hunks = True
            elif line.startswith("new file mode"):
                current["status"] = "added"
                continue
            elif line.startswith("deleted file mode"):
                current["status"] = "deleted"
                continue
            elif line.startswith("rename from "):
                current["status"], current["oldPath"] = "renamed", _unquote(line[len("rename from "):])
                continue
            elif line.startswith("rename to "):
                current["path"] = _unquote(line[len("rename to "):])
                continue
            elif line.startswith("--- "):
                name = line[4:].rstrip("\t")  # git ends names with spaces in them with a tab
                if name != "/dev/null":
                    current["oldPath"] = _unquote(name)[2:] if _unquote(name).startswith("a/") else _unquote(name)
                continue
            elif line.startswith("+++ "):
                name = line[4:].rstrip("\t")  # git ends names with spaces in them with a tab
                if name != "/dev/null":
                    current["path"] = _unquote(name)[2:] if _unquote(name).startswith("b/") else _unquote(name)
                continue
            elif line.startswith(("Binary files ", "GIT binary patch")):
                current["binary"] = True
                continue
            else:
                continue
        if line.startswith("+"):
            current["additions"] += 1
        elif line.startswith("-"):
            current["deletions"] += 1
        hunk_lines.append(line)
    finish()
    for entry in files:
        if entry["status"] == "added":
            entry["oldPath"] = None
        elif entry["status"] == "deleted" and entry["path"] is None:
            entry["path"] = entry["oldPath"]
        if entry["status"] == "modified" and entry["oldPath"] == entry["path"]:
            entry["oldPath"] = None
        if entry["path"] is None:
            entry["path"] = entry["oldPath"] or ""
    return files, truncated_any


def _is_hidden(*paths: str | None) -> bool:
    """Whether a changed file's content must stay on the PC; unknown names count as secret."""
    known = [p for p in paths if p]
    return not known or any(is_secret(p) for p in known)


def _hide_refused(
    root: str, files: list[dict[str, Any]], ctx: FileContext, *, on_disk: bool
) -> list[dict[str, Any]]:
    """``on_disk``: the patch came from the working tree, so where the file really is counts."""
    for entry in files:
        paths = [p for p in (entry["path"], entry["oldPath"]) if p]
        reason = NEVER_SECRET if _is_hidden(*paths) else None
        for path in paths:
            if reason:
                break
            if on_disk:
                reason = _blocked(root, path, ctx)
                if (not reason and path == entry["path"] and entry["status"] != "deleted"
                        and not os.path.lexists(_full(root, path))):
                    reason = filepolicy.BLOCKED_OUTSIDE  # content from a file we could not judge
            else:  # history: the content comes from git's objects, only the name is judged
                try:
                    filepolicy.judge(_full(root, path), ctx.resolved_roots, ctx.protected)
                except PathNotAllowed:
                    reason = filepolicy.BLOCKED_OUTSIDE
                except Blocked as e:
                    reason = e.reason
        entry["blocked"] = reason
        if reason:
            entry["patch"], entry["truncated"] = None, False
    return files


def _untracked_diffs(git: str, root: str, file: str | None, ctx: FileContext) -> list[dict[str, Any]]:
    args = ["ls-files", "--others", "--exclude-standard", "-z", "--"]
    if file:
        args.append(f":(literal){file}")
    out, _ = run_git(git, args, root)
    entries = []
    names = [p for p in _text(out).split("\0") if p and not _listed_outside(root, p, ctx)]
    for path in names[:MAX_UNTRACKED_DIFF_FILES]:
        hidden = _is_hidden(path) or _blocked(root, path, ctx) is not None
        content = None if hidden else _read_untracked(root, path, ctx)
        entry: dict[str, Any] = {"path": path, "oldPath": None, "status": "untracked", "additions": 0,
                                 "deletions": 0, "binary": content is None and not hidden, "patch": None,
                                 "truncated": False}
        if content is not None:
            lines = content.splitlines()
            entry["additions"] = len(lines)
            shown = lines[:MAX_FILE_PATCH_LINES]
            patch = f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + line for line in shown)
            entry["truncated"] = len(shown) < len(lines) or len(patch) > MAX_FILE_PATCH_CHARS
            entry["patch"] = patch[:MAX_FILE_PATCH_CHARS]
        entries.append(entry)
    return entries


def diff(git: str, root: str, *, commit: object = None, file: object = None,
         ctx: FileContext | None = None) -> dict[str, Any]:
    """The changes of one commit (against its first parent), or of the working tree against HEAD."""
    ctx = ctx or FileContext(roots=(root,))
    relative = check_file(root, file)
    pathspec = [f":(literal){relative}"] if relative else []
    common = ["--patch", "--find-renames", "--no-ext-diff", "--no-textconv", "--no-color",
              "--src-prefix=a/", "--dst-prefix=b/"]  # parse_patch reads these two
    result: dict[str, Any] = {"root": root, "commit": None}
    if commit is not None:
        sha = check_commit(commit)
        meta, _ = run_git(git, ["log", "-1", "--numstat", "--diff-merges=first-parent", f"--format={_LOG_FORMAT}",
                                sha, "--"], root)
        commits = parse_log(_text(meta))
        if not commits:
            raise GitError(f"commit bulunamadı: {sha}")
        result["commit"] = commits[0]
        out, raw_truncated = run_git(git, ["show", "--format=", "--diff-merges=first-parent", *common, sha, "--",
                                           *pathspec], root)
        files, truncated = parse_patch(_text(out))
    else:
        base = "HEAD" if _has_head(git, root) else EMPTY_TREE
        out, raw_truncated = run_git(git, ["diff", *common, base, "--", *pathspec], root)
        files, truncated = parse_patch(_text(out))
        files += _untracked_diffs(git, root, relative, ctx)
    result["files"] = _hide_refused(root, files, ctx, on_disk=commit is None)
    result["truncated"] = truncated or raw_truncated
    return result
