"""A scripted ACP agent shaped like `gemini --acp` (same option ids and update kinds).

Prompt text picks the script:
  merhaba  chunks of a reply, a thought, a plan and an echo of the prompt
  yaz      an edit that needs approval; writes hello.txt only if allowed
  uzun     waits until the client sends session/cancel
  model    replies with the current model and the command line arguments
Set FAKE_ACP_NEEDS_KEY=1 to require `authenticate` before session/new.
`session/set_model` accepts any model id except ones starting with "bad".
"""

import json
import os
import sys
from pathlib import Path

sys.stdin.reconfigure(encoding="utf-8")  # real agents speak UTF-8 on their pipes
sys.stdout.reconfigure(encoding="utf-8")

SESSION = "acp-sess-1"
OPTIONS = [  # what Gemini CLI offers for an edit
    {"optionId": "proceed_always", "name": "Allow All Edits", "kind": "allow_always"},
    {"optionId": "proceed_once", "name": "Allow", "kind": "allow_once"},
    {"optionId": "cancel", "name": "Reject", "kind": "reject_once"},
]


def send(message):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


def update(payload):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": SESSION, "update": payload}})


def reply(request_id, result):
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def wait_for_cancel():
    while True:
        message = read()
        if message is None or message.get("method") == "session/cancel":
            return


cwd = Path.cwd()
argv = sys.argv[1:]
model = argv[argv.index("-m") + 1] if "-m" in argv else "default-model"
authed = os.environ.get("FAKE_ACP_NEEDS_KEY") != "1"
while True:
    message = read()
    if message is None:
        break
    method, request_id, params = message.get("method"), message.get("id"), message.get("params") or {}
    if method == "initialize":
        reply(request_id, {"protocolVersion": 1, "authMethods": [
            {"id": "oauth-personal", "name": "Log in with Google"},
            {"id": "gemini-api-key", "name": "Gemini API key"}]})
    elif method == "authenticate":
        if params.get("methodId") == "gemini-api-key" and os.environ.get("GEMINI_API_KEY"):
            authed = True
            reply(request_id, {})
        else:
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": "no key"}})
    elif method == "session/new":
        if not authed:
            send({"jsonrpc": "2.0", "id": request_id,
                  "error": {"code": -32000, "message": "Gemini API key is missing or not configured."}})
        else:
            cwd = Path(params["cwd"])
            reply(request_id, {"sessionId": SESSION})
    elif method == "session/set_model":
        if params.get("modelId", "").startswith("bad"):
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "unknown model"}})
        else:
            model = params["modelId"]
            reply(request_id, {})
    elif method == "session/prompt":
        text = params["prompt"][0]["text"]
        update({"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": text}})
        if "merhaba" in text:
            update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "selamlaşma"}})
            update({"sessionUpdate": "plan", "entries": []})
            update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "mer"}})
            update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "haba"}})
            reply(request_id, {"stopReason": "end_turn"})
        elif "yaz" in text:
            target = str(cwd / "hello.txt")
            call = {"toolCallId": "write-1", "title": "WriteFile hello.txt", "kind": "edit", "status": "pending",
                    "locations": [{"path": target}],
                    "content": [{"type": "diff", "path": target, "oldText": None, "newText": "selam"}]}
            update({"sessionUpdate": "tool_call", **call})
            send({"jsonrpc": "2.0", "id": 900, "method": "session/request_permission",
                  "params": {"sessionId": SESSION, "toolCall": call, "options": OPTIONS}})
            cancelled = False
            while True:  # ACP clients may send session/cancel before answering
                answer = read()
                if answer.get("method") == "session/cancel":
                    cancelled = True
                elif answer.get("id") == 900:
                    break
            outcome = answer["result"]["outcome"]
            if outcome["outcome"] == "cancelled":
                update({"sessionUpdate": "tool_call_update", "toolCallId": "write-1", "status": "failed"})
                if not cancelled:
                    wait_for_cancel()
                reply(request_id, {"stopReason": "cancelled"})
                continue
            if outcome["optionId"] in ("proceed_once", "proceed_always"):
                Path(target).write_text("selam", encoding="utf-8")
                update({"sessionUpdate": "tool_call_update", "toolCallId": "write-1", "status": "completed",
                        "content": [{"type": "content", "content": {"type": "text", "text": "wrote hello.txt"}}]})
                update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "yazdım"}})
            else:
                update({"sessionUpdate": "tool_call_update", "toolCallId": "write-1", "status": "failed",
                        "content": [{"type": "content", "content": {"type": "text", "text": "rejected"}}]})
                update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "yazmadım"}})
            reply(request_id, {"stopReason": "end_turn"})
        elif "model" in text:
            update({"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"model={model} args={' '.join(argv)}"}})
            reply(request_id, {"stopReason": "end_turn"})
        elif "uzun" in text:
            wait_for_cancel()
            reply(request_id, {"stopReason": "cancelled"})
        else:
            reply(request_id, {"stopReason": "end_turn"})
