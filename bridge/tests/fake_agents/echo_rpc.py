"""A tiny JSON-RPC agent for StdioRpcPeer tests. One message per line on stdin/stdout."""

import json
import subprocess
import sys

sys.stdin.reconfigure(encoding="utf-8")  # real agents speak UTF-8 on their pipes
sys.stdout.reconfigure(encoding="utf-8")


def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


send({"jsonrpc": "2.0", "method": "hello", "params": {"from": "fake"}})
children = []
while True:
    message = read()
    if message is None:
        break
    if "method" not in message:
        continue
    method, request_id, params = message["method"], message.get("id"), message.get("params", {})
    if method == "echo":
        send({"jsonrpc": "2.0", "id": request_id, "result": params})
    elif method == "fail":
        send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32001, "message": "nope"}})
    elif method == "ask":
        send({"jsonrpc": "2.0", "id": "srv-1", "method": params.get("question", "client/question"), "params": {"q": 1}})
        answer = read()
        send({"jsonrpc": "2.0", "id": request_id, "result": {"clientSaid": answer}})
    elif method == "spawn_child":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        children.append(child)
        send({"jsonrpc": "2.0", "id": request_id, "result": {"pid": child.pid}})
    elif method == "exit":
        sys.exit(3)
