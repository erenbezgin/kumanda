"""ACP adapter: agents that speak the Agent Client Protocol on stdio.

Two of them: Gemini CLI (``gemini --acp``) and the Antigravity CLI
(``agy acp``). The bridge is the ACP client. It advertises no file system or terminal
capabilities, so the agent uses its own tools and asks for approval through
``session/request_permission``, which goes into the common approval flow.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

from .. import schema as s
from ..errors import AgentStartError
from . import acp_convert as convert
from .stdio_rpc import RpcPeerError, UnsupportedRequest
from .rpc_session import RpcAgentSession

log = logging.getLogger(__name__)

ACP_PROTOCOL_VERSION = 1
AUTH_REQUIRED = -32000
API_KEY_METHOD = "gemini-api-key"


class AcpSession(RpcAgentSession):
    agent = "acp"

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.agent_session_id: str | None = None
        self.auth_methods: list[str] = []

    def peer_argv(self) -> list[str]:
        return [*self.command, "--acp"]

    async def handshake(self) -> None:
        assert self.peer is not None
        info = await self.peer.request("initialize", {
            "protocolVersion": ACP_PROTOCOL_VERSION,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        }, timeout=60)
        if isinstance(info, Mapping):
            self.auth_methods = [m.get("id") for m in info.get("authMethods") or [] if isinstance(m, Mapping)]
        try:
            created = await self._new_session()
        except RpcPeerError as e:
            if e.code != AUTH_REQUIRED or not self._can_use_api_key():
                raise AgentStartError(f"{self.agent}: {e.message}") from e
            try:
                await self.peer.request("authenticate", {"methodId": API_KEY_METHOD}, timeout=60)
                created = await self._new_session()
            except RpcPeerError as e2:
                raise AgentStartError(f"{self.agent}: {e2.message}") from e2
        self.agent_session_id = str(created.get("sessionId")) if isinstance(created, Mapping) else None
        if not self.agent_session_id:
            raise AgentStartError(f"{self.agent}: session/new returned no sessionId")
        await self.choose_model(created)
        self.agent_info({"agentSessionId": self.agent_session_id})

    async def choose_model(self, created: Mapping[str, Any]) -> None:
        """Apply the requested model after session/new (if the agent takes it that way)."""

    async def _new_session(self) -> Any:
        assert self.peer is not None
        return await self.peer.request("session/new", {"cwd": self.cwd, "mcpServers": []}, timeout=120)

    def _can_use_api_key(self) -> bool:
        env = self.peer_env() or os.environ
        return API_KEY_METHOD in self.auth_methods and bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"))

    async def run_turn(self, text: str) -> dict[str, Any]:
        assert self.peer is not None
        try:
            result = await self.peer.request("session/prompt", {
                "sessionId": self.agent_session_id,
                "prompt": [{"type": "text", "text": text}],
            })
        except RpcPeerError as e:
            if self.interrupted:
                return convert.turn_end(None, interrupted=True)
            return {"sessionUpdate": s.TURN_END, "status": s.STATUS_ERROR, "stopReason": None, "isError": True,
                    "errorMessage": s.truncate_text(e.message, 2000)}
        return convert.turn_end(result, interrupted=self.interrupted)

    async def interrupt(self) -> None:
        if self.peer is not None:
            self.peer.notify("session/cancel", {"sessionId": self.agent_session_id})

    def on_notification(self, method: str, params: dict[str, Any]) -> None:
        if method != "session/update" or params.get("sessionId") != self.agent_session_id:
            return
        update = params.get("update")
        if isinstance(update, Mapping):
            for converted in convert.convert_update(update):
                self.emit(converted)

    async def on_request(self, method: str, params: dict[str, Any]) -> Any:
        if method != "session/request_permission":
            raise UnsupportedRequest(method)  # fs/*, terminal/*: not advertised
        raw = params.get("toolCall")
        tool_call = convert.tool_call(raw if isinstance(raw, Mapping) else {})
        decision = await self.ask_permission(tool_call)
        outcome = convert.permission_outcome(params.get("options"), decision.option_id)
        if decision.option_id == s.OPTION_DENY_AND_STOP and self.peer is not None:
            # ACP: the client cancels the turn and answers pending requests with "cancelled".
            self.peer.notify("session/cancel", {"sessionId": self.agent_session_id})
        return outcome


class GeminiSession(AcpSession):
    """Gemini CLI: the model is a command line option; it has no effort setting."""

    agent = "gemini"

    def peer_argv(self) -> list[str]:
        return [*self.command, "--acp", *(["-m", self.model] if self.model else [])]


class AntigravitySession(AcpSession):
    """Antigravity CLI (``agy acp``).

    agy's model ids carry the effort (``gemini-4-neon-high``), and
    ``session/set_model`` sets both at once (FINDINGS.md §5).
    """

    agent = "antigravity"

    def peer_argv(self) -> list[str]:
        return [*self.command, "acp"]

    async def choose_model(self, created: Mapping[str, Any]) -> None:
        if not self.model:
            return
        assert self.peer is not None
        model_id = antigravity_model_id(self.model, self.effort)
        try:
            await self.peer.request("session/set_model", {"sessionId": self.agent_session_id, "modelId": model_id},
                                    timeout=60)
        except RpcPeerError as e:
            raise AgentStartError(f"antigravity: model {model_id!r} seçilemedi: {e.message}") from e
        current = created.get("models") if isinstance(created, Mapping) else None
        if isinstance(current, Mapping):
            log.info("session %s: agy model %s -> %s", self.session_id, current.get("currentModelId"), model_id)


def antigravity_model_id(model: str, effort: str | None) -> str:
    """``gemini-4-neon`` + ``high`` -> ``gemini-4-neon-high`` (agy's own model ids)."""
    return f"{model}-{effort}" if effort else model
