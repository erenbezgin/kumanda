r"""Smoke test with the real agents: a greeting and one approved file write each.

Starts its own bridge (throwaway workspace, free port, like e2e_test_page.py)
and talks to it over the WebSocket protocol. For every agent that initialize
reports as available (or the ones named on the command line) it:

  1. opens a session in a fresh project folder
  2. asks for "merhaba" and checks the reply
  3. asks for hello.txt containing "selam", approves every request, checks the file
  4. closes the session

Uses your logins and costs a few turns of each agent. Run from bridge/:

    .venv\Scripts\python scripts\smoke_agents.py            # every available agent
    .venv\Scripts\python scripts\smoke_agents.py codex      # only Codex
    .venv\Scripts\python scripts\smoke_agents.py gemini/antigravity --model gemini-3.8-flash --effort low

A target is ``agent`` or ``agent/backend``. The run folder is created under
C:\kumanda-tmp (see testroot.py) and deleted at the end: not under %TEMP%,
where the bridge refuses to run sessions and agy would not ask before writing.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
import os
import time
from pathlib import Path
from typing import Any

import websockets
from e2e_test_page import BridgeProcess, Workspace, free_port, log
from testroot import new_run_folder

GREETING = "Sadece 'merhaba' de, başka hiçbir şey yapma ve hiçbir araç kullanma."
WRITE = ("Bu klasörde hello.txt adında bir dosya oluştur ve içine yalnızca selam yaz. "
         "Başka hiçbir şey yapma.")


class Client:
    def __init__(self, ws: Any):
        self.ws = ws
        self.next_id = 0
        self.responses: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.updates: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async for raw in self.ws:
            message = json.loads(raw)
            if message.get("method") == "session/update":
                self.updates.append(message["params"])
            elif message.get("method") == "session/request_permission":
                params = message["params"]
                self.approvals.append(params)
                log(f"   approval: {params['toolCall'].get('title')} -> allow")
                await self.ws.send(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                                               "result": {"outcome": {"outcome": "selected", "optionId": "allow"}}}))
            elif "id" in message and message["id"] in self.responses:
                self.responses.pop(message["id"]).set_result(message)

    async def call(self, method: str, timeout: float = 300, **params: Any) -> dict[str, Any]:
        self.next_id += 1
        future = asyncio.get_running_loop().create_future()
        self.responses[self.next_id] = future
        await self.ws.send(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}))
        message = await asyncio.wait_for(future, timeout)
        if "error" in message:
            raise RuntimeError(f"{method}: {message['error']}")
        return message["result"]

    def texts(self, session_id: str, after: int) -> str:
        return "".join(u["update"]["content"]["text"] for u in self.updates
                       if u["sessionId"] == session_id and u["seq"] > after
                       and u["update"]["sessionUpdate"] == "agent_message_chunk")

    def last_seq(self) -> int:
        return self.updates[-1]["seq"] if self.updates else 0


async def smoke(client: Client, target: str, project: Path, options: dict[str, str]) -> None:
    project.mkdir(parents=True, exist_ok=True)
    agent, _, backend = target.partition("/")
    params = {**options, **({"backend": backend} if backend else {})}
    created = await client.call("session/new", cwd=str(project), agent=agent, **params)
    sid = created["sessionId"]
    log(f"{target}: session {sid} via {created.get('backend')}, model {created.get('model')}, "
        f"effort {created.get('effort')}")
    try:
        mark = client.last_seq()
        result = await client.call("session/prompt", sessionId=sid, prompt=[{"type": "text", "text": GREETING}])
        reply = client.texts(sid, mark)
        log(f"{agent}: greeting -> {result['status']}: {reply.strip()[:80]!r}")
        if result["status"] != "completed" or "merhaba" not in reply.lower():
            raise AssertionError(f"{agent}: unexpected greeting result {result} / {reply!r}")
        mark, approvals = client.last_seq(), len(client.approvals)
        result = await client.call("session/prompt", sessionId=sid, prompt=[{"type": "text", "text": WRITE}])
        hello = project / "hello.txt"
        content = hello.read_text(encoding="utf-8", errors="replace").strip() if hello.exists() else None
        log(f"{agent}: write -> {result['status']}, approvals {len(client.approvals) - approvals}, "
            f"hello.txt = {content!r}; reply {client.texts(sid, mark).strip()[:80]!r}")
        if content is None or "selam" not in content:
            raise AssertionError(f"{agent}: hello.txt was not written ({result})")
        if len(client.approvals) == approvals:
            raise AssertionError(f"{agent}: the write did not ask for approval")
    finally:
        await client.call("session/close", sessionId=sid, timeout=90)
        log(f"{agent}: session closed")


async def main_async(bridge: BridgeProcess, workspace: Workspace, wanted: list[str],
                     options: dict[str, str]) -> list[str]:
    failures: list[str] = []
    async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", proxy=None, max_size=8_000_000) as ws:
        client = Client(ws)
        info = await client.call("initialize", token=bridge.token, clientInfo={"name": "smoke", "version": "0"})
        available = set()
        for agent in info["agents"]:
            for backend in agent.get("backends") or []:
                log(f"{agent['id']}/{backend['id']}: {backend['status']} - {backend['message']}")
                if backend["status"] == "available":
                    available.add(f"{agent['id']}/{backend['id']}")
            if agent["status"] == "available":
                available.add(agent["id"])
        for target in wanted or sorted(a for a in available if "/" not in a):
            if target not in available:
                log(f"{target}: skipped, not available")
                continue
            try:
                name = target.replace("/", "-")
                await smoke(client, target, workspace.projects / f"{name}-{int(time.time())}", options)
            except Exception as e:
                log(f"{target}: FAILED: {e}")
                failures.append(target)
        client.reader.cancel()
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("agents", nargs="*", help="agent or agent/backend to test (default: every available agent)")
    parser.add_argument("--model", help="model for session/new")
    parser.add_argument("--effort", help="effort for session/new")
    parser.add_argument("--workspace-dir", type=Path,
                        help="where to create the run folder (default: KUMANDA_TEST_ROOT or C:/kumanda-tmp)")
    parser.add_argument("--keep", action="store_true", help="keep the workspace")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if args.workspace_dir:
        os.environ["KUMANDA_TEST_ROOT"] = str(args.workspace_dir)
    workspace = Workspace(new_run_folder("smoke"))
    options = {k: v for k, v in (("model", args.model), ("effort", args.effort)) if v}
    port = free_port()
    workspace.write_config(port, None)
    bridge = BridgeProcess(workspace, port)
    failures = ["bridge"]
    try:
        bridge.start()
        bridge.wait_healthy()
        failures = asyncio.run(main_async(bridge, workspace, args.agents, options))
    finally:
        bridge.stop()
    log("SMOKE PASSED" if not failures else f"SMOKE FAILED: {', '.join(failures)}")
    if failures or args.keep:
        log(f"workspace kept: {workspace.root}")
    else:
        workspace.remove()
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
