"""Pure conversion between ``codex app-server`` (v2 protocol) and the common schema.

Codex reports work as thread items (agent message, reasoning, command
execution, file change, MCP tool call, ...). Items become ACP-style message
chunks and tool calls; approval requests become the common
``session/request_permission`` flow, and our decisions become Codex's.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .. import schema as s

TOOL_ITEM_TYPES = {"commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall", "webSearch"}
APPROVAL_METHODS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "execCommandApproval",  # v1 API
    "applyPatchApproval",  # v1 API
}

# "C:\...\powershell.exe" -Command "Set-Content ..."  ->  Set-Content ...
_SHELL_WRAPPER = re.compile(
    r'^"?[^"]*?\b(?:powershell|pwsh)(?:\.exe)?"?\s+(?:-\w+\s+)*?-Command\s+"(?P<body>.*)"\s*$',
    re.IGNORECASE | re.DOTALL,
)
_CMD_WRAPPER = re.compile(r'^"?[^"]*?\bcmd(?:\.exe)?"?\s+/[cC]\s+(?P<body>.*)$', re.DOTALL)


def display_command(command: object) -> str:
    """The command a person would type, without Codex's shell wrapper."""
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    text = str(command or "").strip()
    match = _SHELL_WRAPPER.match(text)
    if match:
        return match.group("body").replace('\\"', '"')
    match = _CMD_WRAPPER.match(text)
    return match.group("body").strip() if match else text


def _short(text: str, limit: int = 80) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def _change_kind(kind: object) -> str:
    if isinstance(kind, Mapping):
        return str(kind.get("type", "update"))
    return str(kind or "update")


def file_changes(changes: object) -> list[dict[str, Any]]:
    """FileUpdateChange list (v2) or the v1 ``fileChanges`` map, as plain dicts."""
    result: list[dict[str, Any]] = []
    if isinstance(changes, list):
        for change in changes:
            if isinstance(change, Mapping):
                result.append({"path": str(change.get("path", "")), "kind": _change_kind(change.get("kind")),
                               "diff": str(change.get("diff") or "")})
    elif isinstance(changes, Mapping):
        for path, change in changes.items():
            diff = ""
            if isinstance(change, Mapping):
                diff = str(change.get("unified_diff") or change.get("content") or "")
            result.append({"path": str(path), "kind": _change_kind(change.get("type") if isinstance(change, Mapping) else None),
                           "diff": diff})
    return result


def command_tool_call(item_id: str, command: object, cwd: object = None, reason: object = None) -> dict[str, Any]:
    shown = display_command(command)
    raw: dict[str, Any] = {"command": shown}
    if cwd:
        raw["cwd"] = str(cwd)
    if reason:
        raw["reason"] = str(reason)
    return {
        "toolCallId": item_id,
        "toolName": "Shell",
        "title": f"Shell: {_short(shown)}",
        "kind": "execute",
        "status": "pending",
        "rawInput": s.truncate_value(raw),
    }


def file_change_tool_call(item_id: str, changes: list[dict[str, Any]], reason: object = None) -> dict[str, Any]:
    paths = [c["path"] for c in changes if c.get("path")]
    names = ", ".join(p.replace("\\", "/").rsplit("/", 1)[-1] for p in paths[:3]) + ("…" if len(paths) > 3 else "")
    raw: dict[str, Any] = {"changes": changes}
    if len(changes) == 1:  # lets the app preview a single file like a Write/Edit
        raw = {"file_path": changes[0]["path"], "content": changes[0]["diff"], "changes": changes}
    if reason:
        raw["reason"] = str(reason)
    call: dict[str, Any] = {
        "toolCallId": item_id,
        "toolName": "Edit",
        "title": f"Edit {names}" if names else "Edit",
        "kind": "edit",
        "status": "pending",
        "rawInput": s.truncate_value(raw),
    }
    if paths:
        call["locations"] = [{"path": p} for p in paths]
    return call


def item_tool_call(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """A started tool-like item -> common ``tool_call`` fields (None for other items)."""
    item_type = item.get("type")
    item_id = str(item.get("id", ""))
    if item_type == "commandExecution":
        return command_tool_call(item_id, item.get("command"), item.get("cwd"))
    if item_type == "fileChange":
        return file_change_tool_call(item_id, file_changes(item.get("changes")))
    if item_type == "mcpToolCall":
        name = f"{item.get('server', 'mcp')}.{item.get('tool', '')}"
        args = item.get("arguments")
        return {"toolCallId": item_id, "toolName": name, "title": name, "kind": "other", "status": "pending",
                "rawInput": s.truncate_value(dict(args)) if isinstance(args, Mapping) else {}}
    if item_type == "dynamicToolCall":
        name = str(item.get("tool", "tool"))
        args = item.get("arguments")
        return {"toolCallId": item_id, "toolName": name, "title": name, "kind": "other", "status": "pending",
                "rawInput": s.truncate_value(dict(args)) if isinstance(args, Mapping) else {}}
    if item_type == "webSearch":
        query = str(item.get("query") or "")
        return {"toolCallId": item_id, "toolName": "WebSearch", "title": f"WebSearch: {_short(query)}" if query else "WebSearch",
                "kind": "fetch", "status": "pending", "rawInput": {"query": query} if query else {}}
    return None


def _item_output(item: Mapping[str, Any]) -> str:
    item_type = item.get("type")
    if item_type == "commandExecution":
        output = str(item.get("aggregatedOutput") or "").replace("\r\n", "\n").rstrip()
        exit_code = item.get("exitCode")
        if isinstance(exit_code, int) and exit_code != 0:
            output = f"{output}\n(exit code {exit_code})".strip()
        return output
    if item_type == "fileChange":
        return "\n".join(f"{c['path']}\n{c['diff']}".strip() for c in file_changes(item.get("changes")))
    if item_type == "mcpToolCall":
        error = item.get("error")
        if isinstance(error, Mapping):
            return str(error.get("message", ""))
        result = item.get("result")
        if isinstance(result, Mapping):
            texts = [str(c.get("text", "")) for c in result.get("content") or [] if isinstance(c, Mapping)]
            return "\n".join(t for t in texts if t)
    if item_type == "dynamicToolCall":
        texts = [str(c.get("text", "")) for c in item.get("contentItems") or [] if isinstance(c, Mapping)]
        return "\n".join(t for t in texts if t)
    return ""


def _item_status(item: Mapping[str, Any]) -> str:
    status = item.get("status")
    if status in ("failed", "declined") or item.get("success") is False or item.get("error"):
        return "failed"
    return "completed"


def convert_item(event: str, item: Mapping[str, Any], started: set[str]) -> list[dict[str, Any]]:
    """``item/started`` or ``item/completed`` -> common updates. ``started`` tracks tool items shown."""
    item_type = item.get("type")
    item_id = str(item.get("id", ""))
    if item_type in TOOL_ITEM_TYPES:
        call = item_tool_call(item)
        updates: list[dict[str, Any]] = []
        if call is not None and item_id not in started:
            started.add(item_id)
            updates.append({"sessionUpdate": s.TOOL_CALL, **call})
        if event == "item/completed":
            update: dict[str, Any] = {"sessionUpdate": s.TOOL_CALL_UPDATE, "toolCallId": item_id,
                                      "status": _item_status(item)}
            output = _item_output(item)
            if output:
                update["content"] = [{"type": "content", "content": s.text_content(output)}]
            updates.append(update)
        return updates
    if event != "item/completed":
        return []
    if item_type == "agentMessage":
        text = str(item.get("text") or "")
        return [{"sessionUpdate": s.AGENT_MESSAGE_CHUNK, "content": s.text_content(text)}] if text else []
    if item_type == "reasoning":
        parts = [str(p) for p in [*(item.get("summary") or []), *(item.get("content") or [])] if p]
        text = "\n\n".join(parts)
        return [{"sessionUpdate": s.AGENT_THOUGHT_CHUNK, "content": s.text_content(text)}] if text else []
    if item_type == "plan":
        text = str(item.get("text") or "")
        return [{"sessionUpdate": s.AGENT_THOUGHT_CHUNK, "content": s.text_content(text)}] if text else []
    return []  # userMessage (the bridge records the prompt), compaction, review markers, ...


def approval_tool_call(method: str, params: Mapping[str, Any],
                       file_items: Mapping[str, list[dict[str, Any]]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """An approval request -> (common tool call, extra request fields)."""
    reason = params.get("reason")
    extra: dict[str, Any] = {"description": str(reason)} if reason else {}
    if method == "item/commandExecution/requestApproval":
        item_id = str(params.get("itemId", ""))
        return command_tool_call(item_id, params.get("command"), params.get("cwd")), extra
    if method == "execCommandApproval":
        item_id = str(params.get("callId", ""))
        return command_tool_call(item_id, params.get("command"), params.get("cwd")), extra
    if method == "item/fileChange/requestApproval":
        item_id = str(params.get("itemId", ""))
        call = file_change_tool_call(item_id, file_items.get(item_id, []))
        if params.get("grantRoot"):
            extra["blockedPath"] = str(params["grantRoot"])
        return call, extra
    if method == "applyPatchApproval":
        item_id = str(params.get("callId", ""))
        return file_change_tool_call(item_id, file_changes(params.get("fileChanges"))), extra
    # item/permissions/requestApproval: extra network or file system access
    permissions = params.get("permissions")
    return {
        "toolCallId": str(params.get("itemId", "")),
        "toolName": "Permissions",
        "title": "Ek izin: " + ", ".join(k for k, v in (permissions or {}).items() if v) if isinstance(permissions, Mapping) else "Ek izin",
        "kind": "other",
        "status": "pending",
        "rawInput": s.truncate_value(dict(permissions)) if isinstance(permissions, Mapping) else {},
    }, extra


def approval_response(method: str, params: Mapping[str, Any], option_id: str, note: str | None = None) -> dict[str, Any]:
    """Our decision -> the response Codex expects for that request type."""
    if method in ("execCommandApproval", "applyPatchApproval"):
        if option_id == s.OPTION_ALLOW:
            return {"decision": "approved"}
        if option_id == s.OPTION_DENY_AND_STOP:
            return {"decision": "abort"}
        return {"decision": {"denied": {"rejection": note or "The user denied this from the kumanda remote."}}}
    if method == "item/permissions/requestApproval":
        granted = {k: v for k, v in (params.get("permissions") or {}).items() if v} if option_id == s.OPTION_ALLOW else {}
        return {"permissions": granted, "scope": "turn"}
    decision = {s.OPTION_ALLOW: "accept", s.OPTION_DENY: "decline", s.OPTION_DENY_AND_STOP: "cancel"}[option_id]
    return {"decision": decision}


def turn_end(turn: Mapping[str, Any], *, interrupted: bool) -> dict[str, Any]:
    """A completed Codex turn -> ``turn_end``."""
    status = turn.get("status")
    duration = turn.get("durationMs") if isinstance(turn.get("durationMs"), int) else None
    update: dict[str, Any] = {"sessionUpdate": s.TURN_END, "durationMs": duration}
    if status == "interrupted" or (interrupted and status != "completed"):
        update.update(status=s.STATUS_CANCELLED_BY_USER, stopReason="cancelled", isError=False)
    elif status == "failed":
        error = turn.get("error")
        message = str(error.get("message")) if isinstance(error, Mapping) and error.get("message") else "turn failed"
        update.update(status=s.STATUS_ERROR, stopReason=None, isError=True, errorMessage=s.truncate_text(message, 2000))
    else:
        update.update(status=s.STATUS_COMPLETED, stopReason="end_turn", isError=False)
    return update
