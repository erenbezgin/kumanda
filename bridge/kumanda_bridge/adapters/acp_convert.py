"""Pure conversion between an ACP agent (Gemini CLI) and the common schema.

The common schema already uses ACP names, so most updates pass through. What
changes: content blocks are reduced to text, ACP extras the app does not show
(plans, command lists, mode changes) are dropped, and the agent's own echo of
the user message is dropped because the bridge records the prompt itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .. import schema as s

PASSTHROUGH_TEXT = {s.AGENT_MESSAGE_CHUNK, s.AGENT_THOUGHT_CHUNK}
ACP_TOOL_STATUSES = {"pending", "in_progress", "completed", "failed"}


def content_text(block: object) -> str:
    """An ACP ContentBlock as text; non-text blocks become a placeholder."""
    if not isinstance(block, Mapping):
        return ""
    if block.get("type") == "text":
        return str(block.get("text", ""))
    if block.get("type") == "resource_link":
        return str(block.get("uri", "[resource]"))
    return f"[{block.get('type', 'content')}]"


def tool_content_text(items: object) -> str:
    """ACP ToolCallContent list (content / diff / terminal) as text."""
    parts: list[str] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type")
        if kind == "content":
            parts.append(content_text(item.get("content")))
        elif kind == "diff":
            parts.append(f"{item.get('path', '')}\n" + "\n".join(
                [f"- {line}" for line in str(item.get("oldText") or "").splitlines()]
                + [f"+ {line}" for line in str(item.get("newText") or "").splitlines()]))
        elif kind == "terminal":
            parts.append("[terminal]")
    return "\n".join(p for p in parts if p)


def diff_content(items: object) -> list[dict[str, Any]]:
    """ACP ``diff`` ToolCallContent items, kept as they are (texts shortened)."""
    diffs = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping) and item.get("type") == "diff" and isinstance(item.get("path"), str):
            diffs.append({"type": "diff", "path": item["path"],
                          "oldText": s.truncate_text(str(item.get("oldText") or "")) if item.get("oldText") else None,
                          "newText": s.truncate_text(str(item.get("newText") or ""))})
    return diffs


def _diff_input(items: object) -> dict[str, Any] | None:
    """An edit's diff content as rawInput the app can preview (file_path / old_string / new_string)."""
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping) and item.get("type") == "diff":
            return {"file_path": item.get("path"), "old_string": item.get("oldText") or "",
                    "new_string": item.get("newText") or ""}
    return None


def tool_call(update: Mapping[str, Any]) -> dict[str, Any]:
    """ACP ToolCall / ToolCallUpdate -> common ``tool_call`` fields."""
    raw_input = update.get("rawInput")
    if not isinstance(raw_input, Mapping):
        raw_input = _diff_input(update.get("content")) or {}
    title = str(update.get("title") or update.get("toolCallId") or "")
    call: dict[str, Any] = {
        "toolCallId": str(update.get("toolCallId", "")),
        "title": title,
        "kind": update.get("kind") if update.get("kind") in s.TOOL_KINDS else "other",
        "status": "pending",
        "rawInput": s.truncate_value(dict(raw_input)),
    }
    if isinstance(update.get("name"), str) and update["name"]:  # agy adds its tool name (write_file, ...)
        call["toolName"] = update["name"]
    diffs = diff_content(update.get("content"))
    if diffs:  # the app previews edits from these, whatever the agent's own input keys are
        call["content"] = diffs
    locations = [
        {"path": loc["path"]}
        for loc in update.get("locations") or []
        if isinstance(loc, Mapping) and isinstance(loc.get("path"), str)
    ]
    if locations:
        call["locations"] = locations
    return call


def convert_update(update: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One ACP ``session/update`` payload -> zero or more common updates."""
    kind = update.get("sessionUpdate")
    if kind in PASSTHROUGH_TEXT:
        text = content_text(update.get("content"))
        return [{"sessionUpdate": kind, "content": s.text_content(text)}] if text else []
    if kind == s.TOOL_CALL:
        call = tool_call(update)
        status = update.get("status")
        if status in ACP_TOOL_STATUSES:
            call["status"] = status
        return [{"sessionUpdate": s.TOOL_CALL, **call}]
    if kind == s.TOOL_CALL_UPDATE:
        result: dict[str, Any] = {"sessionUpdate": s.TOOL_CALL_UPDATE, "toolCallId": str(update.get("toolCallId", ""))}
        if update.get("status") in ACP_TOOL_STATUSES:
            result["status"] = update["status"]
        text = tool_content_text(update.get("content"))
        if text:
            result["content"] = [{"type": "content", "content": s.text_content(text)}]
        if isinstance(update.get("title"), str):
            result["title"] = update["title"]
        return [result]
    # user_message_chunk (the bridge records the prompt itself), plan,
    # available_commands_update, current_mode_update, ...: not shown.
    return []


def pick_option(options: object, decision: str) -> str | None:
    """The agent's optionId for allow / deny, preferring the one-time kinds."""
    wanted = ("allow_once", "allow_always") if decision == s.OPTION_ALLOW else ("reject_once", "reject_always")
    available = [o for o in options if isinstance(o, Mapping)] if isinstance(options, list) else []
    for kind in wanted:
        for option in available:
            if option.get("kind") == kind and isinstance(option.get("optionId"), str):
                return option["optionId"]
    return None


def permission_outcome(options: object, decision: str) -> dict[str, Any]:
    """Our decision -> ACP RequestPermissionOutcome. deny_and_stop is ``cancelled``."""
    if decision != s.OPTION_DENY_AND_STOP:
        option_id = pick_option(options, decision)
        if option_id is not None:
            return {"outcome": {"outcome": "selected", "optionId": option_id}}
    return {"outcome": {"outcome": "cancelled"}}


def turn_end(result: object, *, interrupted: bool) -> dict[str, Any]:
    """ACP PromptResponse -> ``turn_end``."""
    stop_reason = result.get("stopReason") if isinstance(result, Mapping) else None
    if stop_reason == "cancelled" or (interrupted and stop_reason is None):
        status, stop_reason = s.STATUS_CANCELLED_BY_USER, "cancelled"
    elif stop_reason in ("end_turn", "max_tokens", "max_turn_requests", "refusal"):
        status = s.STATUS_COMPLETED
    else:
        status, stop_reason = s.STATUS_COMPLETED, "end_turn"
    return {"sessionUpdate": s.TURN_END, "status": status, "stopReason": stop_reason, "isError": False}
