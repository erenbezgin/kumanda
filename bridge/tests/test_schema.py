import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny, ToolPermissionContext

from kumanda_bridge import schema as s
from kumanda_bridge.adapters.claude_convert import (
    convert_message,
    permission_extra,
    permission_tool_call,
    to_sdk_permission_result,
    turn_end_update,
)


def assistant(*blocks, **kw):
    return AssistantMessage(content=list(blocks), model="claude-test", **kw)


def result(subtype="success", *, is_error=False, terminal_reason=None, **kw):
    return ResultMessage(
        subtype=subtype,
        duration_ms=1200,
        duration_api_ms=900,
        is_error=is_error,
        num_turns=2,
        session_id="cli-session",
        total_cost_usd=0.01,
        terminal_reason=terminal_reason,
        **kw,
    )


# ----------------------------------------------------------- message conversion


def test_text_and_thinking_become_acp_chunks():
    updates = convert_message(assistant(ThinkingBlock(thinking="hmm", signature="sig"), TextBlock(text="merhaba")))
    assert updates == [
        {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hmm"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "merhaba"}},
    ]


def test_tool_use_becomes_pending_tool_call():
    block = ToolUseBlock(id="toolu_1", name="Write", input={"file_path": "C:/p/hello.txt", "content": "selam"})
    [update] = convert_message(assistant(block))
    assert update == {
        "sessionUpdate": "tool_call",
        "toolCallId": "toolu_1",
        "toolName": "Write",
        "title": "Write C:/p/hello.txt",
        "kind": "edit",
        "status": "pending",
        "rawInput": {"file_path": "C:/p/hello.txt", "content": "selam"},
        "locations": [{"path": "C:/p/hello.txt"}],
    }


@pytest.mark.parametrize(
    "name,tool_input,kind,title",
    [
        ("Bash", {"command": "ls -la"}, "execute", "Bash: ls -la"),
        ("Grep", {"pattern": "TODO"}, "search", "Grep TODO"),
        ("WebFetch", {"url": "https://example.com"}, "fetch", "WebFetch https://example.com"),
        ("mcp__srv__thing", {}, "other", "mcp__srv__thing"),
    ],
)
def test_tool_kind_and_title_mapping(name, tool_input, kind, title):
    [update] = convert_message(assistant(ToolUseBlock(id="t", name=name, input=tool_input)))
    assert (update["kind"], update["title"]) == (kind, title)


def test_tool_results_become_tool_call_updates():
    msg = UserMessage(
        content=[
            ToolResultBlock(tool_use_id="toolu_1", content="ok", is_error=False),
            ToolResultBlock(tool_use_id="toolu_2", content=[{"type": "text", "text": "boom"}], is_error=True),
        ]
    )
    ok, failed = convert_message(msg)
    assert ok == {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "toolu_1",
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": "ok"}}],
    }
    assert failed["status"] == "failed"
    assert failed["content"][0]["content"]["text"] == "boom"


def test_subagent_updates_carry_parent_tool_call():
    [update] = convert_message(assistant(TextBlock(text="inner"), parent_tool_use_id="toolu_task"))
    assert update["parentToolCallId"] == "toolu_task"


def test_long_strings_are_truncated():
    [update] = convert_message(assistant(TextBlock(text="x" * (s.MAX_TEXT_CHARS + 50))))
    assert update["content"]["text"].endswith("[truncated 50 chars]")


def test_messages_without_updates():
    assert convert_message(SystemMessage(subtype="init", data={})) == []
    assert convert_message(UserMessage(content="plain prompt echo")) == []
    assert convert_message(result()) == []  # handled by turn_end_update


# ------------------------------------------------------------------- turn_end


def test_success_is_completed_end_turn():
    end = turn_end_update(result(stop_reason="end_turn", terminal_reason="completed"), interrupted=False)
    assert (end["status"], end["stopReason"], end["isError"]) == ("completed", "end_turn", False)
    assert end["sessionUpdate"] == "turn_end"


def test_interrupt_caused_error_is_cancelled_by_user_not_error():
    end = turn_end_update(result("error_during_execution", is_error=True), interrupted=True)
    assert (end["status"], end["stopReason"], end["isError"]) == ("cancelled_by_user", "cancelled", False)
    assert "errorMessage" not in end


def test_cli_reported_abort_is_cancelled_even_without_our_flag():
    end = turn_end_update(result("error_during_execution", is_error=True, terminal_reason="aborted_tools"), interrupted=False)
    assert end["status"] == "cancelled_by_user"


def test_real_execution_error_stays_an_error():
    end = turn_end_update(result("error_during_execution", is_error=True, errors=["API down"]), interrupted=False)
    assert (end["status"], end["isError"], end["errorMessage"]) == ("error", True, "API down")


def test_success_after_an_interrupt_request_is_still_completed():
    # The turn finished before the interrupt landed: report what happened.
    assert turn_end_update(result(), interrupted=True)["status"] == "completed"


def test_max_turns_maps_to_acp_stop_reason():
    end = turn_end_update(result("error_max_turns", is_error=True), interrupted=False)
    assert (end["status"], end["stopReason"]) == ("completed", "max_turn_requests")


# ------------------------------------------------------------- permissions


def test_permission_tool_call_prefers_cli_title():
    ctx = ToolPermissionContext(tool_use_id="toolu_9", title="Claude wants to write hello.txt", display_name="Write file")
    tool_call = permission_tool_call("Write", {"file_path": "hello.txt", "content": "x"}, ctx)
    assert tool_call["toolCallId"] == "toolu_9"
    assert tool_call["title"] == "Claude wants to write hello.txt"
    assert tool_call["kind"] == "edit"
    assert permission_extra(ctx) == {"displayName": "Write file"}


def test_allow_passes_the_original_input_back():
    res = to_sdk_permission_result(s.OPTION_ALLOW, {"file_path": "a", "content": "b"})
    assert isinstance(res, PermissionResultAllow)
    assert res.updated_input == {"file_path": "a", "content": "b"}


def test_deny_continues_and_includes_the_users_note():
    res = to_sdk_permission_result(s.OPTION_DENY, {}, note="başka isim kullan")
    assert isinstance(res, PermissionResultDeny)
    assert res.interrupt is False
    assert "başka isim kullan" in res.message


def test_deny_and_stop_interrupts():
    res = to_sdk_permission_result(s.OPTION_DENY_AND_STOP, {})
    assert isinstance(res, PermissionResultDeny) and res.interrupt is True


def test_timeout_denies_without_interrupt():
    res = to_sdk_permission_result(s.OPTION_DENY, {}, decided_by="timeout")
    assert res.interrupt is False and "in time" in res.message


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"outcome": {"outcome": "selected", "optionId": "allow"}}, ("allow", None)),
        ({"outcome": {"outcome": "selected", "optionId": "deny"}, "message": "  neden  "}, ("deny", "neden")),
        ({"outcome": {"outcome": "selected", "optionId": "deny_and_stop"}}, ("deny_and_stop", None)),
        ({"outcome": {"outcome": "cancelled"}}, ("deny_and_stop", None)),
    ],
)
def test_parse_permission_outcome(payload, expected):
    assert s.parse_permission_outcome(payload) == expected


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "allow",
        {},
        {"outcome": "selected"},
        {"outcome": {"outcome": "selected", "optionId": "allow_always"}},
        {"outcome": {"outcome": "maybe"}},
        {"outcome": {"outcome": "selected", "optionId": "deny"}, "message": 5},
    ],
)
def test_parse_permission_outcome_rejects_garbage(payload):
    with pytest.raises(ValueError):
        s.parse_permission_outcome(payload)


def test_prompt_text_accepts_acp_text_blocks_only():
    assert s.prompt_text([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]) == "a\n\nb"
    for bad in (None, [], "text", [{"type": "image", "data": ""}], [{"type": "text", "text": "  "}]):
        with pytest.raises(ValueError):
            s.prompt_text(bad)
