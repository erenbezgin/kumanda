"""Read-only view of the Claude Code conversations held on the PC (desktop app, CLI, IDE).

Claude Code writes each conversation to ``~/.claude/projects/<folder>/<id>.jsonl``.
The phone may list and follow the ones that belong to an allowed folder:

- a conversation is offered only when the folder it started in is inside
  ``allowed_roots``; its id is a file name, never a path;
- only what a person would read is sent: the user's messages, the agent's
  answers and one short line per tool call. Tool input and output, thinking,
  system text and file contents stay on the PC;
- known kinds of secrets are masked in what is sent;
- nothing is written: the conversation on the PC is never touched.

The format is Claude Code's own and may change, so unknown lines are skipped.
All functions are blocking; the server calls them in a worker thread.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import is_path_allowed
from .rules import is_secret

ACTIVE_SECONDS = 120  # written to this recently: someone is working in it
MAX_LISTED = 30
MAX_SCANNED = 200
MAX_ITEMS = 80
MAX_TEXT_CHARS = 20_000
HEAD_BYTES = 256 * 1024
TAIL_BYTES = 512 * 1024
MAX_READ_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 2 * 1024 * 1024
TITLE_CHARS = 120

_ID = re.compile(r"[0-9a-fA-F-]{8,64}")
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
_PASTE_TAG = re.compile(r"</?pasted_content\b[^>]*>")
_MACHINE_START = ("<task-notification>", "<command-", "<local-command", "<bash-", "Caveat: The messages below")
_CALL_NOTE = re.compile(r"\ASpoken on a voice call\b[^:\n]*:\s*")
_CALL_TAIL = re.compile(r"\n+This is how Claude Code surfaces messages .*\Z", re.DOTALL)
_VOICE = {"User (voice): ": "user", "Claude (voice): ": "agent"}
_MASK = "[GİZLİ]"
_SECRETS = (
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[opsu]_[A-Za-z0-9]{16,}|github_pat_\w{16,}|AIza[\w-]{20,}"
               r"|xox[abprs]-[\w-]+|tskey-[\w-]+|npm_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{12,})"),
    re.compile(r"kumanda-terminal:\d+:\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
)
_SECRET_VALUE = re.compile(
    r"((?:token|secret|password|passwd|api[_-]?key|access[_-]?key)[\"']?\s*[=:]\s*[\"']?)([^\s\"'&,;]{8,})", re.IGNORECASE)
_BEARER = re.compile(r"\b(Bearer\s+)[^\s\"']{8,}", re.IGNORECASE)


class ConversationNotFound(LookupError):
    """No such conversation, or it is not in an allowed folder."""


def default_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "projects"


def mask(text: str) -> str:
    for pattern in _SECRETS:
        text = pattern.sub(_MASK, text)
    text = _BEARER.sub(lambda m: m.group(1) + _MASK, text)
    return _SECRET_VALUE.sub(lambda m: m.group(1) + _MASK, text)


# ------------------------------------------------------------------ parsing


def _blocks(content: object) -> Iterator[Mapping[str, Any]]:
    if isinstance(content, str):
        yield {"type": "text", "text": content}
    elif isinstance(content, list):
        yield from (b for b in content if isinstance(b, Mapping))


def _spoken(content: object) -> str:
    """The words a person wrote, without the text programs added around them."""
    text = "\n".join(str(b.get("text") or "") for b in _blocks(content) if b.get("type") == "text")
    text = _PASTE_TAG.sub("", _REMINDER.sub("", text)).strip()
    text = _CALL_TAIL.sub("", _CALL_NOTE.sub("", text)).strip()
    return "" if text.startswith(_MACHINE_START) else text


def _from_person(row: Mapping[str, Any]) -> bool:
    if row.get("isMeta") or row.get("isCompactSummary") or row.get("isSidechain"):
        return False
    origin = row.get("origin")
    return not isinstance(origin, Mapping) or origin.get("kind") == "human"


def _step(block: Mapping[str, Any]) -> dict[str, Any]:
    """One line about a tool call: its name and what it is about, never its content."""
    given = block.get("input")
    given = given if isinstance(given, Mapping) else {}
    about = given.get("description")
    path = given.get("file_path") or given.get("notebook_path") or given.get("path")
    if isinstance(path, str) and path:
        about = "gizli dosya" if is_secret(path) else re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    return {"role": "tool", "tool": str(block.get("name") or "")[:80],
            "text": mask(str(about)[:200]) if isinstance(about, str) else ""}


def items_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the phone shows for one line of the file (usually nothing)."""
    kind = row.get("type")
    message = row.get("message")
    found: list[dict[str, Any]] = []
    if kind == "user" and isinstance(message, Mapping) and _from_person(row):
        text = _spoken(message.get("content"))
        if text:
            found.append({"role": "user", "text": text})
    elif kind == "attachment" and isinstance(row.get("attachment"), Mapping):
        extra = row["attachment"]  # a message sent while the agent was working
        origin = extra.get("origin")
        if extra.get("type") == "queued_command" and isinstance(origin, Mapping) and origin.get("kind") == "human":
            text = _spoken(extra.get("prompt"))
            if text:
                found.append({"role": "user", "text": text})
    elif kind == "system" and row.get("subtype") == "voice_call_talk":
        said = str(row.get("content") or "")
        for prefix, role in _VOICE.items():
            if said.startswith(prefix):
                found.append({"role": role, "text": said[len(prefix):].strip(), "voice": True})
    elif kind == "assistant" and isinstance(message, Mapping) and not row.get("isSidechain"):
        for block in _blocks(message.get("content")):
            if block.get("type") == "text" and str(block.get("text") or "").strip():
                found.append({"role": "agent", "text": str(block["text"]).strip()})
            elif block.get("type") == "tool_use":
                found.append(_step(block))
    for item in found:
        if item["role"] != "tool":
            item["text"] = mask(item["text"])[:MAX_TEXT_CHARS]
        item["ts"] = row.get("timestamp")
    return found


def _rows(data: bytes, start: int) -> Iterator[tuple[int, dict[str, Any]]]:
    """``(byte offset, row)`` of each complete JSON line in ``data``, which begins at ``start``."""
    offset = start
    for line in data.split(b"\n"):
        if line.startswith(b"{"):
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict):
                yield offset, row
        offset += len(line) + 1


def _collect(data: bytes, start: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for offset, row in _rows(data, start):
        for n, item in enumerate(items_of(row)):
            items.append({"id": f"{offset}.{n}", "at": offset, **item})
    return items


def _without_repeats(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A sentence from a voice call is written twice: as said, and as the message it became."""
    kept: list[dict[str, Any]] = []
    for item in items:
        if item["role"] == "user" and any(
                k["role"] == "user" and k["text"] == item["text"] and (k.get("voice") or item.get("voice"))
                for k in kept[-6:]):
            continue
        kept.append(item)
    return kept


# ------------------------------------------------------------------- files


def _head(path: Path) -> tuple[str | None, str | None]:
    """The folder the conversation started in and its first message."""
    cwd: str | None = None
    first: str | None = None
    with path.open("rb") as f:
        for _, row in _rows(f.read(HEAD_BYTES), 0):
            if cwd is None and isinstance(row.get("cwd"), str):
                cwd = row["cwd"]
            if first is None:
                first = next((i["text"] for i in items_of(row) if i["role"] == "user"), None)
            if cwd and first:
                break
    return cwd, first


def _custom_title(path: Path, size: int) -> str | None:
    title = None
    with path.open("rb") as f:
        start = max(0, size - TAIL_BYTES)
        f.seek(start)
        for _, row in _rows(f.read(TAIL_BYTES), start):
            if row.get("type") == "custom-title" and isinstance(row.get("customTitle"), str):
                title = row["customTitle"]
            elif row.get("type") == "summary" and title is None and isinstance(row.get("summary"), str):
                title = row["summary"]
    return title


def _describe(path: Path, roots: Sequence[str]) -> dict[str, Any] | None:
    try:
        stat = path.stat()
        cwd, first = _head(path)
        if not cwd or not is_path_allowed(cwd, roots):
            return None
        title = _custom_title(path, stat.st_size) or first
    except OSError:
        return None
    if not title:
        return None  # nothing was said in it
    return {
        "conversationId": path.stem,
        "cwd": cwd,
        "title": mask(" ".join(title.split()))[:TITLE_CHARS],
        "updatedAt": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "active": time.time() - stat.st_mtime < ACTIVE_SECONDS,
    }


def _files(base: Path) -> list[Path]:
    found: list[tuple[float, Path]] = []
    try:
        folders = [e for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for folder in folders:
        try:
            for entry in os.scandir(folder.path):
                if entry.name.endswith(".jsonl") and _ID.fullmatch(entry.name[:-6]) and entry.is_file(
                        follow_symlinks=False):
                    found.append((entry.stat().st_mtime, Path(entry.path)))
        except OSError:
            continue
    return [path for _, path in sorted(found, key=lambda f: f[0], reverse=True)]


def list_conversations(base: Path, roots: Sequence[str], *, skip: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """The newest conversations in allowed folders; ``skip`` holds those the bridge runs itself."""
    listed: list[dict[str, Any]] = []
    for path in _files(base)[:MAX_SCANNED]:
        if path.stem in skip:
            continue
        info = _describe(path, roots)
        if info is not None:
            listed.append(info)
            if len(listed) >= MAX_LISTED:
                break
    return listed


def find(base: Path, conversation_id: object, roots: Sequence[str]) -> tuple[Path, dict[str, Any]]:
    if isinstance(conversation_id, str) and _ID.fullmatch(conversation_id):
        for path in _files(base):
            if path.stem == conversation_id:
                info = _describe(path, roots)
                if info is not None:
                    return path, info
                break
    raise ConversationNotFound("konuşma bulunamadı ya da izinli klasörlerin dışında")


def read(base: Path, conversation_id: object, roots: Sequence[str], *, before: int | None = None,
         after: int | None = None) -> dict[str, Any]:
    """A page of a conversation, oldest first.

    Without a position: the newest page. ``before``: the page that ends there.
    ``after``: everything written since that position (``end`` of an earlier answer).
    """
    path, info = find(base, conversation_id, roots)
    size = path.stat().st_size
    with path.open("rb") as f:
        if after is not None and after <= size:
            f.seek(after)
            data = f.read(MAX_READ_BYTES)
            complete = data.rfind(b"\n") + 1  # the last line may still be being written
            if complete == 0 and len(data) == MAX_READ_BYTES:
                complete = len(data)  # one enormous line: step over it
            return {**info, "items": _without_repeats(_collect(data[:complete], after)), "start": after,
                    "end": after + complete, "hasMore": False}
        stop = size if before is None else max(0, min(before, size))
        end = stop
        items: list[dict[str, Any]] = []
        cut, position, carry = stop, stop, b""
        while position > 0 and stop - position < MAX_READ_BYTES and len(items) < MAX_ITEMS:
            step = min(CHUNK_BYTES, position)
            position -= step
            f.seek(position)
            data = f.read(step) + carry
            whole = 0 if position == 0 else data.find(b"\n") + 1  # the line cut in half joins the next chunk
            if position > 0 and whole == 0:
                carry = data
                continue
            carry, body = data[:whole], data[whole:]
            if cut == stop and before is None:
                end = position + whole + body.rfind(b"\n") + 1
            cut = position + whole
            items = _collect(body, cut) + items
    items = _without_repeats(items)
    if len(items) > MAX_ITEMS:
        items = items[-MAX_ITEMS:]
        # whole lines only, so that the next page neither repeats nor skips a block
        cut = items[0]["at"]
        items = [i for i in items if i["at"] > cut] or items
        cut = items[0]["at"]
    return {**info, "items": items, "start": cut, "end": end, "hasMore": cut > 0}
