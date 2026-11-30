"""Codex adapter against a scripted app-server (tests/fake_agents/fake_codex.py)."""

import asyncio
import json
import os

import pytest
from agent_harness import Harness, fake_command

from kumanda_bridge.adapters import codex_convert as convert
from kumanda_bridge.adapters.codex import CodexSession
from kumanda_bridge.errors import AgentStartError


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 60))


@pytest.fixture
def codex(tmp_path):
    log = tmp_path / "client.jsonl"
    project = tmp_path / "project"
    project.mkdir()
    harness = Harness()

    def make(**env):
        return CodexSession(
            session_id="sess_test",
            cwd=str(project),
            command=fake_command("fake_codex.py"),
            broker=harness.broker,
            emit=harness.emit,
            env={**os.environ, "FAKE_CODEX_LOG": str(log), **env},
        )

    def sent():
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return make, harness, project, sent


def prompt_once(make, harness, text, answer=None, note=None):
    async def go():
        session = make()
        await session.start()
        turn = session.submit_prompt(text)
        record = await harness.answer(answer, note) if answer else None
        end = await turn
        await asyncio.sleep(0.2)  # let a deny note reach the agent
        await session.close()
        return session, record, end

    return run(go())


def test_handshake_asks_for_approvals_without_a_sandbox(codex):
    make, harness, project, sent = codex
    session, _, end = prompt_once(make, harness, "merhaba de")
    assert session.thread_id == "019a228f-3b84-7832-a2f4-524610798345"
    by_method = {m.get("method"): m for m in sent()}
    assert by_method["initialize"]["params"]["clientInfo"]["name"] == "kumanda-bridge"
    assert "initialized" in by_method
    assert by_method["thread/start"]["params"] == {
        "cwd": str(project), "approvalPolicy": "untrusted", "sandbox": "danger-full-access"}
    assert by_method["turn/start"]["params"]["input"] == [{"type": "text", "text": "merhaba de", "text_elements": []}]
    # The prompt echo is dropped, reasoning becomes a thought, the reply a message chunk.
    assert harness.kinds() == ["agent_thought_chunk", "agent_message_chunk", "turn_end"]
    assert harness.of_kind("agent_message_chunk")[0]["content"]["text"] == "merhaba"
    assert end == {"sessionUpdate": "turn_end", "durationMs": 1234, "status": "completed",
                   "stopReason": "end_turn", "isError": False}


@pytest.mark.parametrize(
    ("option", "decision", "written", "reply"),
    [("allow", "accept", True, "yazdım"), ("deny", "decline", False, "yazmadım")],
)
def test_command_approval_maps_both_ways(codex, option, decision, written, reply):
    make, harness, project, sent = codex
    _, record, end = prompt_once(make, harness, "hello.txt yaz", option)
    tool_call = record["request"]["toolCall"]
    # The recorded PowerShell wrapper is stripped for display.
    assert tool_call["rawInput"]["command"] == "Set-Content -LiteralPath 'hello.txt' -Value 'selam' -NoNewline"
    assert tool_call["title"].startswith("Shell: Set-Content")
    assert tool_call["kind"] == "execute"
    answers = [m for m in sent() if m.get("id") == 0 and "result" in m]
    assert answers == [{"jsonrpc": "2.0", "id": 0, "result": {"decision": decision}}]
    assert (project / "hello.txt").exists() is written
    texts = [u["content"]["text"] for u in harness.of_kind("agent_message_chunk")]
    # A second message in the same turn starts on a new paragraph.
    assert texts == (["Dosyayı yazıyorum.", "\n\nyazdım"] if written else [reply])
    tool_updates = harness.of_kind("tool_call_update")
    assert tool_updates[-1]["status"] == ("completed" if written else "failed")
    assert end["status"] == "completed"


def test_a_deny_note_is_steered_into_the_turn(codex):
    make, harness, _, sent = codex
    prompt_once(make, harness, "hello.txt yaz", "deny", note="Önce bana sor.")
    steers = [m for m in sent() if m.get("method") == "turn/steer"]
    assert len(steers) == 1
    assert steers[0]["params"]["input"][0]["text"].endswith("Önce bana sor.")
    assert steers[0]["params"]["expectedTurnId"] == "turn-1"


def test_deny_and_stop_cancels_the_turn(codex):
    make, harness, project, sent = codex
    _, _, end = prompt_once(make, harness, "hello.txt yaz", "deny_and_stop")
    assert [m["result"] for m in sent() if m.get("id") == 0 and "result" in m] == [{"decision": "cancel"}]
    assert end["status"] == "cancelled_by_user" and end["isError"] is False
    assert not (project / "hello.txt").exists()


def test_file_change_approval_shows_the_change(codex):
    make, harness, project, _ = codex
    _, record, end = prompt_once(make, harness, "notları duzenle", "allow")
    request = record["request"]
    assert request["description"] == "notes.md oluşturulacak"
    assert request["toolCall"]["kind"] == "edit"
    assert request["toolCall"]["title"] == "Edit notes.md"
    assert request["toolCall"]["rawInput"]["content"] == "+# Notlar"
    assert request["toolCall"]["locations"] == [{"path": str(project / "notes.md")}]
    assert (project / "notes.md").read_text(encoding="utf-8") == "# Notlar"
    assert end["status"] == "completed"


def test_cancel_interrupts_and_a_failed_turn_is_an_error(codex):
    make, harness, _, sent = codex

    async def go():
        session = make()
        await session.start()
        turn = session.submit_prompt("uzun iş")
        await asyncio.sleep(0.3)
        assert await session.cancel()
        cancelled = await turn
        failed = await session.submit_prompt("hata ver")
        await session.close()
        return cancelled, failed

    cancelled, failed = run(go())
    assert cancelled["status"] == "cancelled_by_user"
    assert any(m.get("method") == "turn/interrupt" for m in sent())
    assert failed["status"] == "error" and failed["errorMessage"] == "model overloaded"
    assert harness.of_kind("agent_error") == []  # willRetry errors are not shown


def test_signed_out_codex_does_not_start(codex):
    make, _, _, _ = codex
    with pytest.raises(AgentStartError, match="codex login"):
        run(make(FAKE_CODEX_LOGGED_OUT="1").start())


# ------------------------------------------------------------------ conversion


def test_display_command_strips_shell_wrappers():
    recorded = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command "Get-ChildItem -Force"'
    assert convert.display_command(recorded) == "Get-ChildItem -Force"
    assert convert.display_command('pwsh.exe -NoProfile -Command "echo \\"hi\\""') == 'echo "hi"'
    assert convert.display_command("cmd.exe /c dir") == "dir"
    assert convert.display_command(["git", "status"]) == "git status"


def test_v1_approvals_and_permission_requests():
    assert convert.approval_response("execCommandApproval", {}, "allow") == {"decision": "approved"}
    assert convert.approval_response("applyPatchApproval", {}, "deny_and_stop") == {"decision": "abort"}
    assert convert.approval_response("execCommandApproval", {}, "deny", "hayır") == {
        "decision": {"denied": {"rejection": "hayır"}}}
    params = {"itemId": "p1", "permissions": {"network": {"enabled": True}, "fileSystem": None}}
    assert convert.approval_response("item/permissions/requestApproval", params, "allow") == {
        "permissions": {"network": {"enabled": True}}, "scope": "turn"}
    assert convert.approval_response("item/permissions/requestApproval", params, "deny") == {
        "permissions": {}, "scope": "turn"}
    call, _ = convert.approval_tool_call("applyPatchApproval", {
        "callId": "c1", "fileChanges": {"a.txt": {"type": "add", "content": "x"}}}, {})
    assert call["title"] == "Edit a.txt" and call["kind"] == "edit"


def test_items_without_a_started_event_still_get_a_tool_call():
    started: set[str] = set()
    updates = convert.convert_item("item/completed", {
        "type": "commandExecution", "id": "e1", "command": "ls", "status": "failed",
        "aggregatedOutput": "boom\r\n", "exitCode": 2}, started)
    assert [u["sessionUpdate"] for u in updates] == ["tool_call", "tool_call_update"]
    assert updates[1]["status"] == "failed"
    assert updates[1]["content"][0]["content"]["text"] == "boom\n(exit code 2)"


def test_model_goes_to_the_thread_and_effort_to_each_turn(codex, tmp_path):
    _make, harness, project, sent = codex
    log = tmp_path / "client.jsonl"

    async def go():
        session = CodexSession(session_id="sess_m", cwd=str(project), command=fake_command("fake_codex.py"),
                               broker=harness.broker, emit=harness.emit,
                               env={**os.environ, "FAKE_CODEX_LOG": str(log)}, model="gpt-6-luna", effort="high")
        await session.start()
        await session.submit_prompt("merhaba")
        await session.close()

    run(go())
    by_method = {m.get("method"): m for m in sent() if m.get("method")}
    assert by_method["thread/start"]["params"]["model"] == "gpt-6-luna"
    assert by_method["turn/start"]["params"]["effort"] == "high"


def test_no_model_or_effort_leaves_codex_defaults(codex):
    make, _harness, _project, sent = codex

    async def go():
        session = make()
        await session.start()
        await session.submit_prompt("merhaba")
        await session.close()

    run(go())
    by_method = {m.get("method"): m for m in sent() if m.get("method")}
    assert "model" not in by_method["thread/start"]["params"]
    assert "effort" not in by_method["turn/start"]["params"]
