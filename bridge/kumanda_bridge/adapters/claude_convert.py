"""Pure conversion between claude-agent-sdk objects and the common schema."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import (
    PermissionResultAllow,
    PermissionResultDeny,
    ToolPermissionContext,
)

from .. import schema as s

# terminal_reason values the CLI reports for a turn cancelled via interrupt.
ABORTED_TERMINAL_REASONS = frozenset({"aborted_streaming", "aborted_tools"})
_STOP_REASONS = {"max_tokens": "max_tokens", "refusal": "refusal"}

DENY_MESSAGE = "The user denied this tool call from the kumanda remote."
DENY_AND_STOP_MESSAGE = "The user denied this tool call and stopped the current turn."
TIMEOUT_MESSAGE = "No approval arrived in time, so this tool call was denied automatically."


def tool_call_from_use(block: ToolUseBlock) -> dict[str, Any]:
    tool_input = block.input if isinstance(block.input, Mapping) else {}
    update: dict[str, Any] = {
        "sessionUpdate": s.TOOL_CALL,
        "toolCallId": block.id,
        "toolName": block.name,
        "title": s.tool_title(block.name, tool_input),
        "kind": s.tool_kind(block.name),
        "status": "pending",
        "rawInput": s.truncate_value(dict(tool_input)),
    }
    locations = s.tool_locations(tool_input)
    if locations:
        update["locations"] = locations
    return update


def tool_result_text(content: object) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, Mapping):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(f"[{item.get('type', 'content')}]")
    return "\n".join(parts)


def tool_result_update(block: ToolResultBlock) -> dict[str, Any]:
    update: dict[str, Any] = {
        "sessionUpdate": s.TOOL_CALL_UPDATE,
        "toolCallId": block.tool_use_id,
        "status": "failed" if block.is_error else "completed",
    }
    text = tool_result_text(block.content)
    if text:
        update["content"] = [{"type": "content", "content": s.text_content(text)}]
    return update


def convert_message(message: object) -> list[dict[str, Any]]:
    """SDK message -> zero or more ``session/update`` payloads.

    ResultMessage is not converted here: it becomes ``turn_end`` via
    :func:`turn_end_update`, which also needs to know whether we interrupted.
    """
    updates: list[dict[str, Any]] = []
    if isinstance(message, AssistantMessage):
        for block in message.content:
            if isinstance(block, TextBlock) and block.text:
                updates.append({"sessionUpdate": s.AGENT_MESSAGE_CHUNK, "content": s.text_content(block.text)})
            elif isinstance(block, ThinkingBlock) and block.thinking:
                updates.append({"sessionUpdate": s.AGENT_THOUGHT_CHUNK, "content": s.text_content(block.thinking)})
            elif isinstance(block, ToolUseBlock):
                updates.append(tool_call_from_use(block))
            elif isinstance(block, ToolResultBlock):
                updates.append(tool_result_update(block))
        if message.error:
            updates.append({"sessionUpdate": s.AGENT_ERROR, "message": str(message.error)})
        parent = message.parent_tool_use_id
    elif isinstance(message, UserMessage) and isinstance(message.content, list):
        updates = [tool_result_update(b) for b in message.content if isinstance(b, ToolResultBlock)]
        parent = message.parent_tool_use_id
    else:
        return []
    if parent:  # emitted inside a subagent (Task tool)
        for update in updates:
            update["parentToolCallId"] = parent
    return updates


def turn_end_update(result: ResultMessage, *, interrupted: bool) -> dict[str, Any]:
    """ResultMessage -> ``turn_end``.

    An ``error_during_execution`` caused by our own interrupt (deny_and_stop or
    session/cancel) is a user cancellation, not an error. The CLI's
    terminal_reason also flags interrupts that came from elsewhere.
    """
    cancelled = (interrupted and result.subtype == "error_during_execution") or (
        result.terminal_reason in ABORTED_TERMINAL_REASONS
    )
    error_message: str | None = None
    if cancelled:
        status, stop_reason, is_error = s.STATUS_CANCELLED_BY_USER, "cancelled", False
    elif result.subtype == "error_max_turns":
        status, stop_reason, is_error = s.STATUS_COMPLETED, "max_turn_requests", False
    elif result.subtype == "success" and not result.is_error:
        status, stop_reason, is_error = s.STATUS_COMPLETED, _STOP_REASONS.get(result.stop_reason or "", "end_turn"), False
    else:
        status, stop_reason, is_error = s.STATUS_ERROR, None, True
        error_message = "; ".join(result.errors or []) or result.result or result.subtype
    update: dict[str, Any] = {
        "sessionUpdate": s.TURN_END,
        "status": status,
        "stopReason": stop_reason,
        "isError": is_error,
        "subtype": result.subtype,
        "terminalReason": result.terminal_reason,
        "durationMs": result.duration_ms,
        "numTurns": result.num_turns,
        "costUsd": result.total_cost_usd,
    }
    if error_message:
        update["errorMessage"] = s.truncate_text(error_message, 2000)
    return update


def permission_tool_call(tool_name: str, tool_input: Mapping[str, Any], context: ToolPermissionContext) -> dict[str, Any]:
    """ACP ToolCallUpdate describing the call that needs approval."""
    tool_call: dict[str, Any] = {
        "toolCallId": context.tool_use_id,
        "toolName": tool_name,
        "title": context.title or s.tool_title(tool_name, tool_input),
        "kind": s.tool_kind(tool_name),
        "status": "pending",
        "rawInput": s.truncate_value(dict(tool_input)),
    }
    locations = s.tool_locations(tool_input)
    if locations:
        tool_call["locations"] = locations
    return tool_call


def permission_extra(context: ToolPermissionContext) -> dict[str, Any]:
    """kumanda extension fields for ``session/request_permission`` params."""
    extra = {
        "displayName": context.display_name,
        "description": context.description,
        "blockedPath": context.blocked_path,
        "decisionReason": context.decision_reason,
        "agentId": context.agent_id,
    }
    return {k: v for k, v in extra.items() if v}


def to_sdk_permission_result(
    option_id: str, tool_input: Mapping[str, Any], *, note: str | None = None, decided_by: str = "client"
) -> PermissionResultAllow | PermissionResultDeny:
    if option_id == s.OPTION_ALLOW:
        # Pass the input back explicitly so the tool runs with exactly what was approved.
        return PermissionResultAllow(updated_input=dict(tool_input))
    if decided_by == "timeout":
        base = TIMEOUT_MESSAGE
    elif option_id == s.OPTION_DENY_AND_STOP:
        base = DENY_AND_STOP_MESSAGE
    else:
        base = DENY_MESSAGE
    message = f"{base} User's note: {note}" if note else base
    return PermissionResultDeny(message=message, interrupt=option_id == s.OPTION_DENY_AND_STOP)
