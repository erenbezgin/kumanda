"""Agent-independent event schema, named after ACP (Agent Client Protocol).

Wire format: JSON-RPC 2.0 objects over WebSocket text frames. Every agent
adapter converts its native events into the ``session/update`` payloads below,
so phone clients only ever see one schema. Documented in ``bridge/SCHEMA.md``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

PROTOCOL_VERSION = 1
JSONRPC_VERSION = "2.0"

# ---------------------------------------------------------------- method names
M_INITIALIZE = "initialize"
M_SESSION_NEW = "session/new"
M_SESSION_PROMPT = "session/prompt"
M_SESSION_CANCEL = "session/cancel"
M_SESSION_UPDATE = "session/update"
M_REQUEST_PERMISSION = "session/request_permission"
# kumanda extensions (not in ACP core)
M_SESSION_CLOSE = "session/close"
M_SESSION_LIST = "session/list"
M_SESSION_HISTORY = "session/history"
M_CONVERSATIONS_LIST = "conversations/list"
M_CONVERSATIONS_READ = "conversations/read"
M_FOLDERS_LIST = "folders/list"
M_AGENTS_LIST = "agents/list"
M_IDE_OPEN = "ide/open"
M_GIT_STATUS = "git/status"
M_GIT_LOG = "git/log"
M_GIT_DIFF = "git/diff"
M_GIT_COMMIT = "git/commit"
M_GIT_WORKTREE_ADD = "git/worktree_add"
M_GIT_WORKTREE_REMOVE = "git/worktree_remove"
M_SET_APPROVAL_MODE = "session/set_approval_mode"
M_VERIFICATION_RUN = "verification/run"
M_PRESENCE_SET = "presence/set"
# Files (SCHEMA.md §11)
M_FILES_LIST = "files/list"
M_FILES_STAT = "files/stat"
M_FILES_READ = "files/read"
M_FILES_SEARCH = "files/search"
M_FILES_DOWNLOAD = "files/download"
M_FILES_WRITE = "files/write"
M_FILES_CREATE_FOLDER = "files/create_folder"
M_FILES_UPLOAD_BEGIN = "files/upload_begin"
M_FILES_UPLOAD_CHUNK = "files/upload_chunk"
M_FILES_UPLOAD_COMMIT = "files/upload_commit"
M_FILES_UPLOAD_ABORT = "files/upload_abort"
M_FILES_DELETE = "files/delete"
# Terminal (SCHEMA.md §12)
M_TERMINAL_CHALLENGE = "terminal/challenge"
M_TERMINAL_UNLOCK = "terminal/unlock"
M_TERMINAL_OPEN = "terminal/open"
M_TERMINAL_LIST = "terminal/list"
M_TERMINAL_ATTACH = "terminal/attach"
M_TERMINAL_DETACH = "terminal/detach"
M_TERMINAL_INPUT = "terminal/input"
M_TERMINAL_RESIZE = "terminal/resize"
M_TERMINAL_ACK = "terminal/ack"  # client notification
M_TERMINAL_CLOSE = "terminal/close"

# ------------------------------------------------------- server notifications
N_FEATURES_CHANGED = "features/changed"
N_PRESENCE_CHANGED = "presence/changed"
N_TERMINAL_OUTPUT = "terminal/output"
N_TERMINAL_EXITED = "terminal/exited"
N_TERMINAL_LOCKED = "terminal/locked"

# ------------------------------------------------------- sessionUpdate: ACP core
USER_MESSAGE_CHUNK = "user_message_chunk"
AGENT_MESSAGE_CHUNK = "agent_message_chunk"
AGENT_THOUGHT_CHUNK = "agent_thought_chunk"
TOOL_CALL = "tool_call"
TOOL_CALL_UPDATE = "tool_call_update"

# -------------------------------------------------- sessionUpdate: kumanda ext.
SESSION_STATE = "session_state"
TURN_END = "turn_end"
PERMISSION_REQUESTED = "permission_requested"
PERMISSION_RESOLVED = "permission_resolved"
AGENT_ERROR = "agent_error"
APPROVAL_MODE = "approval_mode"
VERIFICATION = "verification"

# ------------------------------------------------------- verification states
VERIFICATION_RUNNING = "running"
VERIFICATION_PASSED = "passed"
VERIFICATION_FAILED = "failed"
VERIFICATION_TIMEOUT = "timeout"
VERIFICATION_CANCELLED = "cancelled"
VERIFICATION_ERROR = "error"

# ------------------------------------------------------------- session states
STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_CLOSED = "closed"

# ------------------------------------------------------- permission options
OPTION_ALLOW = "allow"
OPTION_DENY = "deny"  # tell the agent, let it continue
OPTION_DENY_AND_STOP = "deny_and_stop"  # tell the agent and interrupt the turn
PERMISSION_OPTIONS: tuple[dict[str, str], ...] = (
    {"optionId": OPTION_ALLOW, "name": "Allow", "kind": "allow_once"},
    {"optionId": OPTION_DENY, "name": "Deny", "kind": "reject_once"},
    {"optionId": OPTION_DENY_AND_STOP, "name": "Deny and stop", "kind": "reject_once"},
)
OPTION_IDS = frozenset(o["optionId"] for o in PERMISSION_OPTIONS)
MAX_DENY_NOTE_CHARS = 2000

# ----------------------------------------------------------- turn_end.status
STATUS_COMPLETED = "completed"
STATUS_CANCELLED_BY_USER = "cancelled_by_user"
STATUS_ERROR = "error"

# ------------------------------------------------------------ tool call kinds
TOOL_KINDS = frozenset({"read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode", "other"})
TOOL_KIND_BY_NAME = {
    "Read": "read",
    "NotebookRead": "read",
    "Write": "edit",
    "Edit": "edit",
    "MultiEdit": "edit",
    "NotebookEdit": "edit",
    "Bash": "execute",
    "BashOutput": "execute",
    "KillShell": "execute",
    "PowerShell": "execute",
    "Glob": "search",
    "Grep": "search",
    "LS": "search",
    "WebFetch": "fetch",
    "WebSearch": "fetch",
    "TodoWrite": "think",
    "ExitPlanMode": "switch_mode",
}

# ------------------------------------------------------------ JSON-RPC errors
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
AUTH_REQUIRED = -32000  # same code ACP uses for auth_required
PATH_NOT_ALLOWED = -32001
SESSION_NOT_FOUND = -32002
SESSION_BUSY = -32003
AGENT_START_FAILED = -32004
IDE_NOT_AVAILABLE = -32005
NOT_A_REPOSITORY = -32006
GIT_FAILED = -32007
FEATURE_DISABLED = -32008
FILE_NOT_FOUND = -32009
FILE_CHANGED = -32010
FILE_BLOCKED = -32011
TOO_LARGE = -32012
NOT_TEXT = -32013
FILE_FAILED = -32014
TERMINAL_LOCKED = -32015
TERMINAL_NOT_FOUND = -32016
TERMINAL_FAILED = -32017

MAX_TEXT_CHARS = 20_000


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


# --------------------------------------------------------------------- helpers


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def notification(method: str, params: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "method": method, "params": dict(params)}


def request(request_id: str | int, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "method": method, "params": dict(params)}


def result_response(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def error_response(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


def session_update(session_id: str, update: Mapping[str, Any], ts: str | None = None) -> dict[str, Any]:
    """A ``session/update`` notification; the store adds ``params.seq``."""
    return notification(
        M_SESSION_UPDATE, {"sessionId": session_id, "ts": ts or utc_now(), "update": dict(update)}
    )


def truncate_text(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n…[truncated {len(text) - limit} chars]"


def truncate_value(value: Any, limit: int = MAX_TEXT_CHARS) -> Any:
    """Recursively shorten long strings so one event cannot grow without bound."""
    if isinstance(value, str):
        return truncate_text(value, limit)
    if isinstance(value, Mapping):
        return {str(k): truncate_value(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [truncate_value(v, limit) for v in value]
    return value


def text_content(text: str) -> dict[str, str]:
    """ACP ContentBlock of type text."""
    return {"type": "text", "text": truncate_text(text)}


def tool_kind(name: str) -> str:
    return TOOL_KIND_BY_NAME.get(name, "other")


def _short(value: object, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def tool_title(name: str, tool_input: Mapping[str, Any]) -> str:
    """Human-readable one-liner for a tool call."""
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if path:
        return f"{name} {path}"
    if tool_input.get("command"):
        return f"{name}: {_short(tool_input['command'])}"
    if tool_input.get("pattern"):
        return f"{name} {_short(tool_input['pattern'])}"
    if tool_input.get("url"):
        return f"{name} {_short(tool_input['url'])}"
    if tool_input.get("query"):
        return f"{name}: {_short(tool_input['query'])}"
    if tool_input.get("description"):
        return f"{name}: {_short(tool_input['description'])}"
    return name


def tool_locations(tool_input: Mapping[str, Any]) -> list[dict[str, str]]:
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return [{"path": value}]
    return []


def parse_permission_outcome(result: object) -> tuple[str, str | None]:
    """Map a client's response to ``session/request_permission`` to (optionId, note).

    ACP shape: ``{"outcome": {"outcome": "selected", "optionId": "..."}}`` or
    ``{"outcome": {"outcome": "cancelled"}}``. kumanda adds an optional
    ``"message"`` (a note for the agent when denying). ``cancelled`` means the
    client gave up on the turn, so it maps to deny_and_stop.
    """
    if not isinstance(result, Mapping):
        raise ValueError("result must be an object")
    outcome = result.get("outcome")
    if not isinstance(outcome, Mapping):
        raise ValueError("result.outcome must be an object")
    kind = outcome.get("outcome")
    if kind == "cancelled":
        return OPTION_DENY_AND_STOP, None
    if kind != "selected":
        raise ValueError("outcome.outcome must be 'selected' or 'cancelled'")
    option_id = outcome.get("optionId")
    if option_id not in OPTION_IDS:
        raise ValueError(f"unknown optionId: {option_id!r}")
    note = result.get("message")
    if note is not None and not isinstance(note, str):
        raise ValueError("message must be a string")
    note = (note or "").strip()[:MAX_DENY_NOTE_CHARS] or None
    return option_id, note


def prompt_text(prompt: object) -> str:
    """Extract the text of an ACP prompt (list of ContentBlocks)."""
    if not isinstance(prompt, list) or not prompt:
        raise ValueError("prompt must be a non-empty list of content blocks")
    parts: list[str] = []
    for block in prompt:
        if not isinstance(block, Mapping) or block.get("type") != "text":
            raise ValueError("only text content blocks are supported")
        text = block.get("text")
        if not isinstance(text, str):
            raise ValueError("text block needs a string 'text'")
        parts.append(text)
    joined = "\n\n".join(parts).strip()
    if not joined:
        raise ValueError("prompt is empty")
    return joined
