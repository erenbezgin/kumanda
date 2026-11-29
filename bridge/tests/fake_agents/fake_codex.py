"""A scripted `codex app-server` (v2), shaped after a recorded session with codex-cli 0.171.

Prompt text picks the script:
  merhaba  reasoning + a reply
  yaz      a PowerShell Set-Content that needs approval (as recorded on Windows)
  duzenle  a file change (apply_patch) that needs approval
  uzun     runs until turn/interrupt
  hata     the turn fails
FAKE_CODEX_LOGGED_OUT=1 reports no account. FAKE_CODEX_LOG=<path> appends every
message received from the client as JSON lines, for assertions.
"""

import json
import os
import sys
from pathlib import Path

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")

LOG = os.environ.get("FAKE_CODEX_LOG")
THREAD = "019a228f-3b84-7832-a2f4-524610798345"
POWERSHELL = '"C:\\\\WINDOWS\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe"'


def send(message):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    if not line:
        return None
    message = json.loads(line)
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(message, ensure_ascii=False) + "\n")
    return message


def notify(method, params):
    send({"method": method, "params": params})


def item(event, turn, payload):
    notify(event, {"item": payload, "threadId": THREAD, "turnId": turn, "startedAtMs": 1, "completedAtMs": 2})


def agent_message(turn, number, text):
    payload = {"type": "agentMessage", "id": f"msg_{turn}_{number}", "text": "", "phase": "final_answer"}
    item("item/started", turn, payload)
    notify("item/agentMessage/delta", {"threadId": THREAD, "turnId": turn, "itemId": payload["id"], "delta": text})
    item("item/completed", turn, {**payload, "text": text})


def complete(turn, status="completed", error=None):
    notify("turn/completed", {"threadId": THREAD, "turn": {
        "id": turn, "rootTurnId": turn, "items": [], "itemsView": "summary", "status": status,
        "error": error, "startedAt": 1, "completedAt": 2, "durationMs": 1234}})


def wait_answer(request_id, pending_requests):
    """Read until the client answers `request_id`; answer turn/steer and turn/interrupt meanwhile."""
    while True:
        message = read()
        if message is None:
            sys.exit(0)
        if message.get("id") == request_id and "method" not in message:
            return message
        if message.get("method") == "turn/steer":
            send({"id": message["id"], "result": {"turnId": message["params"]["expectedTurnId"]}})
        elif message.get("method"):
            pending_requests.append(message)


cwd = Path.cwd()
turns = 0
while True:
    message = read()
    if message is None:
        break
    method, request_id, params = message.get("method"), message.get("id"), message.get("params") or {}
    if method == "initialize":
        send({"id": request_id, "result": {"userAgent": "codex_cli_rs/0.171.0", "codexHome": "C:\\Users\\x\\.codex",
                                           "platformFamily": "windows", "platformOs": "windows"}})
    elif method == "account/read":
        if os.environ.get("FAKE_CODEX_LOGGED_OUT") == "1":
            send({"id": request_id, "result": {"account": None, "userId": None, "requiresOpenaiAuth": True}})
        else:
            send({"id": request_id, "result": {"account": {"type": "chatgpt", "email": None, "planType": "plus",
                                                           "workspaceName": None}, "userId": "u", "requiresOpenaiAuth": True}})
    elif method == "thread/start":
        cwd = Path(params["cwd"])
        send({"id": request_id, "result": {"thread": {"id": THREAD}, "model": "gpt-5.5-codex", "cwd": str(cwd),
                                           "approvalPolicy": params.get("approvalPolicy"),
                                           "sandbox": {"type": "dangerFullAccess"}}})
        notify("thread/started", {"thread": {"id": THREAD}})
    elif method == "turn/start":
        turns += 1
        turn = f"turn-{turns}"
        text = params["input"][0]["text"]
        send({"id": request_id, "result": {"turn": {"id": turn, "status": "inProgress", "items": []}}})
        notify("turn/started", {"threadId": THREAD, "turn": {"id": turn, "status": "inProgress"}})
        user = {"type": "userMessage", "id": f"user-{turn}", "clientId": None,
                "content": [{"type": "text", "text": text, "text_elements": []}]}
        item("item/started", turn, user)
        item("item/completed", turn, user)
        if "merhaba" in text:
            item("item/completed", turn, {"type": "reasoning", "id": f"rs-{turn}", "summary": ["selamlaşma"], "content": []})
            agent_message(turn, 1, "merhaba")
            complete(turn)
        elif "yaz" in text:
            command = f'{POWERSHELL} -Command "Set-Content -LiteralPath \'hello.txt\' -Value \'selam\' -NoNewline"'
            exec_item = {"type": "commandExecution", "id": f"exec-{turn}", "command": command, "cwd": str(cwd),
                         "processId": None, "source": "agent", "status": "inProgress", "commandActions": [],
                         "aggregatedOutput": None, "exitCode": None, "durationMs": None}
            item("item/started", turn, exec_item)
            notify("thread/status/changed", {"threadId": THREAD, "status": {"type": "active", "activeFlags": ["waitingOnApproval"]}})
            send({"id": 0, "method": "item/commandExecution/requestApproval", "params": {
                "kind": "command", "threadId": THREAD, "turnId": turn, "itemId": exec_item["id"], "startedAtMs": 1,
                "environmentId": "local", "command": command, "cwd": str(cwd),
                "commandActions": [{"type": "unknown", "command": "Set-Content -LiteralPath 'hello.txt' -Value 'selam' -NoNewline"}],
                "availableDecisions": ["accept", "cancel"]}})
            answer = wait_answer(0, [])
            decision = answer["result"]["decision"]
            notify("serverRequest/resolved", {"threadId": THREAD, "requestId": 0})
            if decision == "accept":
                (cwd / "hello.txt").write_text("selam", encoding="utf-8")
                item("item/completed", turn, {**exec_item, "status": "completed", "aggregatedOutput": "", "exitCode": 0})
                agent_message(turn, 1, "Dosyayı yazıyorum.")  # commentary, then the final answer
                agent_message(turn, 2, "yazdım")
                complete(turn)
            elif decision == "decline":
                item("item/completed", turn, {**exec_item, "status": "declined"})
                agent_message(turn, 1, "yazmadım")
                complete(turn)
            else:  # cancel: deny and stop the turn
                item("item/completed", turn, {**exec_item, "status": "declined"})
                complete(turn, "interrupted")
        elif "duzenle" in text:
            target = str(cwd / "notes.md")
            change_item = {"type": "fileChange", "id": f"patch-{turn}", "status": "inProgress",
                           "changes": [{"path": target, "kind": {"type": "add"}, "diff": "+# Notlar"}]}
            item("item/started", turn, change_item)
            send({"id": 1, "method": "item/fileChange/requestApproval", "params": {
                "threadId": THREAD, "turnId": turn, "itemId": change_item["id"], "startedAtMs": 1,
                "reason": "notes.md oluşturulacak", "grantRoot": None}})
            decision = wait_answer(1, [])["result"]["decision"]
            if decision == "accept":
                Path(target).write_text("# Notlar", encoding="utf-8")
            item("item/completed", turn, {**change_item, "status": "completed" if decision == "accept" else "declined"})
            complete(turn)
        elif "uzun" in text:
            while True:
                incoming = read()
                if incoming is None:
                    sys.exit(0)
                if incoming.get("method") == "turn/interrupt":
                    send({"id": incoming["id"], "result": {}})
                    complete(turn, "interrupted")
                    break
        elif "hata" in text:
            notify("error", {"error": {"message": "model overloaded"}, "willRetry": True, "threadId": THREAD, "turnId": turn})
            complete(turn, "failed", {"message": "model overloaded", "codexErrorInfo": None, "additionalDetails": None})
        else:
            complete(turn)
    elif method == "turn/steer":
        send({"id": request_id, "result": {"turnId": params.get("expectedTurnId")}})
    elif request_id is not None and method:
        send({"id": request_id, "error": {"code": -32601, "message": f"unknown method {method}"}})
