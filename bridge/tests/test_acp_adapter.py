"""Gemini/ACP adapter against a scripted ACP agent (tests/fake_agents/fake_acp.py)."""

import asyncio
import os
import sys

import pytest
from agent_harness import Harness, fake_command

from kumanda_bridge.adapters import acp_convert as convert
from kumanda_bridge.adapters.acp import AntigravitySession, GeminiSession, antigravity_model_id
from kumanda_bridge.errors import AgentStartError
from kumanda_bridge.proctree import is_process_alive


def make_session(tmp_path, harness, env=None):
    return GeminiSession(
        session_id="sess_test",
        cwd=str(tmp_path),
        command=fake_command("fake_acp.py"),
        broker=harness.broker,
        emit=harness.emit,
        env=env,
    )


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 60))


def test_reply_chunks_pass_through_and_extras_are_dropped(tmp_path):
    harness = Harness()

    async def go():
        session = make_session(tmp_path, harness)
        await session.start()
        assert session.agent_session_id == "acp-sess-1"
        end = await session.submit_prompt("merhaba de")
        await session.close()
        return end

    end = run(go())
    assert end == {"sessionUpdate": "turn_end", "status": "completed", "stopReason": "end_turn", "isError": False}
    # No user echo and no plan; thought and two message chunks; then the turn end.
    assert harness.kinds() == ["agent_thought_chunk", "agent_message_chunk", "agent_message_chunk", "turn_end"]
    assert [u["content"]["text"] for u in harness.of_kind("agent_message_chunk")] == ["mer", "haba"]


@pytest.mark.parametrize(
    ("option", "written", "last_text"),
    [("allow", True, "yazdım"), ("deny", False, "yazmadım")],
)
def test_edit_approval_goes_through_the_common_flow(tmp_path, option, written, last_text):
    harness = Harness()

    async def go():
        session = make_session(tmp_path, harness)
        await session.start()
        turn = session.submit_prompt("dosya yaz")
        record = await harness.answer(option)
        end = await turn
        await session.close()
        return record, end

    record, end = run(go())
    request = record["request"]
    assert request["toolCall"]["kind"] == "edit"
    assert request["toolCall"]["title"] == "WriteFile hello.txt"
    # The diff becomes an input the app can preview.
    assert request["toolCall"]["rawInput"]["new_string"] == "selam"
    assert request["toolCall"]["locations"] == [{"path": str(tmp_path / "hello.txt")}]
    assert end["status"] == "completed"
    assert (tmp_path / "hello.txt").exists() is written
    assert harness.of_kind("agent_message_chunk")[-1]["content"]["text"] == last_text
    update = harness.of_kind("tool_call_update")[-1]
    assert update["status"] == ("completed" if written else "failed")


def test_deny_and_stop_cancels_the_turn(tmp_path):
    harness = Harness()

    async def go():
        session = make_session(tmp_path, harness)
        await session.start()
        turn = session.submit_prompt("dosya yaz")
        await harness.answer("deny_and_stop")
        end = await turn
        await session.close()
        return end

    end = run(go())
    assert end["status"] == "cancelled_by_user" and end["stopReason"] == "cancelled" and not end["isError"]
    assert not (tmp_path / "hello.txt").exists()


def test_cancel_stops_a_running_turn(tmp_path):
    harness = Harness()

    async def go():
        session = make_session(tmp_path, harness)
        await session.start()
        turn = session.submit_prompt("uzun bir iş")
        await asyncio.sleep(0.3)
        assert await session.cancel()
        end = await turn
        await session.close()
        return end

    assert run(go())["status"] == "cancelled_by_user"


def test_missing_api_key_is_a_start_error_and_a_key_signs_in(tmp_path):
    harness = Harness()
    base = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
    base["FAKE_ACP_NEEDS_KEY"] = "1"

    async def go():
        with pytest.raises(AgentStartError, match="API key is missing"):
            await make_session(tmp_path, harness, env=base).start()
        session = make_session(tmp_path, harness, env={**base, "GEMINI_API_KEY": "test-key"})
        await session.start()
        assert session.agent_session_id == "acp-sess-1"
        await session.close()

    run(go())


@pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are Windows-only")
def test_close_ends_the_agent_process(tmp_path):
    harness = Harness()

    async def go():
        session = make_session(tmp_path, harness)
        await session.start()
        pid = session.peer.pid
        await session.close()
        return pid

    pid = run(go())
    assert not is_process_alive(pid)


# ------------------------------------------------------------------ conversion


def test_tool_content_and_options():
    assert convert.tool_content_text([
        {"type": "content", "content": {"type": "text", "text": "ok"}},
        {"type": "diff", "path": "a.txt", "oldText": "x", "newText": "y"},
        {"type": "terminal", "terminalId": "t"},
    ]) == "ok\na.txt\n- x\n+ y\n[terminal]"
    options = [{"optionId": "always", "kind": "allow_always"}, {"optionId": "once", "kind": "allow_once"},
               {"optionId": "no", "kind": "reject_once"}]
    assert convert.permission_outcome(options, "allow") == {"outcome": {"outcome": "selected", "optionId": "once"}}
    assert convert.permission_outcome(options, "deny") == {"outcome": {"outcome": "selected", "optionId": "no"}}
    assert convert.permission_outcome(options, "deny_and_stop") == {"outcome": {"outcome": "cancelled"}}
    assert convert.permission_outcome([], "allow") == {"outcome": {"outcome": "cancelled"}}


def test_turn_end_mapping():
    assert convert.turn_end({"stopReason": "max_tokens"}, interrupted=False)["status"] == "completed"
    assert convert.turn_end({"stopReason": "cancelled"}, interrupted=False)["status"] == "cancelled_by_user"
    assert convert.turn_end({}, interrupted=False) == {
        "sessionUpdate": "turn_end", "status": "completed", "stopReason": "end_turn", "isError": False}


def test_unknown_kinds_and_bad_kind_values():
    assert convert.convert_update({"sessionUpdate": "available_commands_update"}) == []
    [call] = convert.convert_update({"sessionUpdate": "tool_call", "toolCallId": "t", "title": "x", "kind": "warp"})
    assert call["kind"] == "other" and call["status"] == "pending"


# ---------------------------------------------------------------- models / agy


def test_gemini_cli_gets_the_model_on_its_command_line(tmp_path):
    harness = Harness()

    async def go():
        session = GeminiSession(session_id="sess_m", cwd=str(tmp_path), command=fake_command("fake_acp.py"),
                                broker=harness.broker, emit=harness.emit, model="gemini-3.5-flash")
        await session.start()
        await session.submit_prompt("hangi model")
        await session.close()

    run(go())
    assert harness.of_kind("agent_message_chunk")[-1]["content"]["text"] == "model=gemini-3.5-flash args=--acp -m gemini-3.5-flash"


def make_agy(tmp_path, harness, **options):
    return AntigravitySession(session_id="sess_agy", cwd=str(tmp_path), command=fake_command("fake_acp.py"),
                              broker=harness.broker, emit=harness.emit, **options)


def test_antigravity_runs_agy_acp_and_sets_model_with_effort(tmp_path):
    harness = Harness()

    async def go():
        session = make_agy(tmp_path, harness, model="gemini-4-neon", effort="low")
        await session.start()
        await session.submit_prompt("hangi model")
        await session.close()

    run(go())
    assert harness.of_kind("agent_message_chunk")[-1]["content"]["text"] == "model=gemini-4-neon-low args=acp"


def test_antigravity_without_a_model_keeps_its_default(tmp_path):
    harness = Harness()

    async def go():
        session = make_agy(tmp_path, harness)
        await session.start()
        await session.submit_prompt("hangi model")
        await session.close()

    run(go())
    assert harness.of_kind("agent_message_chunk")[-1]["content"]["text"] == "model=default-model args=acp"


def test_antigravity_unknown_model_is_a_start_error(tmp_path):
    harness = Harness()

    async def go():
        with pytest.raises(AgentStartError, match="seçilemedi"):
            await make_agy(tmp_path, harness, model="bad-model").start()

    run(go())


def test_antigravity_approvals_use_the_common_flow(tmp_path):
    harness = Harness()

    async def go():
        session = make_agy(tmp_path, harness)
        await session.start()
        turn = session.submit_prompt("dosya yaz")
        await harness.answer("allow")
        end = await turn
        await session.close()
        return end

    assert run(go())["status"] == "completed"
    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "selam"


def test_agy_tool_names_are_kept():
    [call] = convert.convert_update({"sessionUpdate": "tool_call", "toolCallId": "c", "name": "run_command",
                                     "title": "Get-ChildItem", "kind": "execute", "status": "in_progress",
                                     "rawInput": {"CommandLine": "Get-ChildItem"}})
    assert call["toolName"] == "run_command" and call["status"] == "in_progress"
    assert convert.tool_call({"toolCallId": "c"}).get("toolName") is None
    assert antigravity_model_id("gemini-4-neon", "high") == "gemini-4-neon-high"
    assert antigravity_model_id("gpt-oss-120b-medium", None) == "gpt-oss-120b-medium"


def test_edit_diffs_travel_as_acp_content():
    call = convert.tool_call({"toolCallId": "c", "name": "edit_file", "kind": "edit", "title": "File app.py",
                              "rawInput": {"Path": "C:/p/app.py", "Target": "a", "Replacement": "b"},
                              "content": [{"type": "diff", "path": "C:/p/app.py", "oldText": "a", "newText": "b"},
                                          {"type": "content", "content": {"type": "text", "text": "x"}}]})
    assert call["content"] == [{"type": "diff", "path": "C:/p/app.py", "oldText": "a", "newText": "b"}]
    assert call["rawInput"] == {"Path": "C:/p/app.py", "Target": "a", "Replacement": "b"}  # the agent's input stays
    new_file = convert.tool_call({"toolCallId": "c", "kind": "edit",
                                  "content": [{"type": "diff", "path": "n.txt", "oldText": None, "newText": "x"}]})
    assert new_file["content"][0]["oldText"] is None
