"""Which models (and reasoning efforts) each backend offers, for the new-session screen.

Lists come from the CLIs where they can tell (FINDINGS.md §5):

- Claude Code: the CLI's initialize answer (``get_server_info()["models"]``)
- Codex: ``codex app-server`` → ``model/list``
- Antigravity: ``agy models`` (ids carry the effort: ``gemini-4-neon-high``)
- Gemini CLI: cannot list without signing in, so a known list

Asking a CLI means starting it, which takes seconds, so lists are fetched in
the background and kept for ``MAX_AGE_SECONDS``. Until then (or when asking
fails) the known list below is used. ``source`` tells which one a client got.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agents import ANTIGRAVITY, CLAUDE_CODE, CODEX_CLI, GEMINI_CLI, AgentStatus, Backend

log = logging.getLogger(__name__)

MAX_AGE_SECONDS = 600.0
LOAD_TIMEOUT_SECONDS = 60.0
EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
SOURCE_CLI = "cli"
SOURCE_KNOWN = "known"


@dataclass(frozen=True)
class ModelOption:
    id: str
    name: str
    description: str = ""
    efforts: tuple[str, ...] = ()
    default_effort: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "description": self.description, "efforts": list(self.efforts),
                "defaultEffort": self.default_effort}


@dataclass(frozen=True)
class ModelList:
    models: tuple[ModelOption, ...] = ()
    default_model: str | None = None  # None: the backend picks
    source: str = SOURCE_KNOWN

    def to_json(self) -> dict[str, Any]:
        return {"models": [m.to_json() for m in self.models], "defaultModel": self.default_model,
                "modelsSource": self.source}


def _efforts(*levels: str) -> tuple[str, ...]:
    return tuple(levels)


_CLAUDE_EFFORTS = _efforts("low", "medium", "high", "xhigh", "max")
_CODEX_EFFORTS = _efforts("low", "medium", "high", "xhigh", "max")

KNOWN: dict[str, ModelList] = {
    CLAUDE_CODE: ModelList((
        ModelOption("opus", "Opus", "Karmaşık işler ve günlük kullanım", _CLAUDE_EFFORTS),
        ModelOption("sonnet", "Sonnet", "Daha basit işler için verimli", _CLAUDE_EFFORTS),
        ModelOption("fable", "Fable", "En zor işler için", _CLAUDE_EFFORTS),
        ModelOption("haiku", "Haiku", "Hızlı cevaplar", _CLAUDE_EFFORTS),
    )),
    CODEX_CLI: ModelList((
        ModelOption("gpt-6-luna", "GPT-6-Luna", "", _CODEX_EFFORTS, "medium"),
        ModelOption("gpt-5.6-terra", "GPT-5.6-Terra", "", _CODEX_EFFORTS, "medium"),
        ModelOption("gpt-5.6-luna", "GPT-5.6-Luna", "", _CODEX_EFFORTS, "medium"),
    )),
    GEMINI_CLI: ModelList((
        ModelOption("gemini-3.8-flash", "Gemini 3.8 Flash"),
        ModelOption("gemini-3.5-flash", "Gemini 3.5 Flash"),
        ModelOption("gemini-3.1-pro-preview", "Gemini 3.1 Pro (önizleme)"),
        ModelOption("gemini-2.5-pro", "Gemini 2.5 Pro"),
        ModelOption("gemini-2.5-flash", "Gemini 2.5 Flash"),
    )),
    ANTIGRAVITY: ModelList((
        ModelOption("gemini-4-neon", "Gemini 4 Neon", "", _efforts("low", "medium", "high", "xhigh"), "high"),
        ModelOption("gemini-3.8-flash", "Gemini 3.8 Flash", "", _efforts("low", "medium", "high"), "high"),
        ModelOption("claude-opus-5-5", "Claude Opus 5.5", "", _efforts("low", "medium", "high"), "high"),
        ModelOption("claude-sonnet-5-5", "Claude Sonnet 5.5", "", _efforts("low", "medium", "high"), "high"),
    )),
}


def _sorted_efforts(levels: Iterable[str]) -> tuple[str, ...]:
    unique = list(dict.fromkeys(level for level in levels if isinstance(level, str) and level))
    return tuple(sorted(unique, key=lambda e: EFFORT_ORDER.index(e) if e in EFFORT_ORDER else len(EFFORT_ORDER)))


# ---------------------------------------------------------------- parsers


def parse_claude_models(models: object) -> ModelList:
    """Claude CLI ``initialize`` → ``models``: ``[{value, displayName, description, supportedEffortLevels}]``."""
    options: list[ModelOption] = []
    for model in models if isinstance(models, list) else []:
        if not isinstance(model, Mapping) or not isinstance(model.get("value"), str):
            continue
        if model["value"] == "default":  # the app offers "default" itself
            continue
        efforts = model.get("supportedEffortLevels") if model.get("supportsEffort") else []
        options.append(ModelOption(model["value"], str(model.get("displayName") or model["value"]),
                                   str(model.get("description") or ""), _sorted_efforts(efforts or [])))
    return ModelList(tuple(options), None, SOURCE_CLI)


def parse_codex_models(result: object) -> ModelList:
    """``model/list`` → ``data: [{model, displayName, supportedReasoningEfforts, defaultReasoningEffort, isDefault}]``."""
    data = result.get("data") if isinstance(result, Mapping) else None
    options: list[ModelOption] = []
    default: str | None = None
    for model in data if isinstance(data, list) else []:
        if not isinstance(model, Mapping) or model.get("hidden"):
            continue
        model_id = model.get("model") or model.get("id")
        if not isinstance(model_id, str):
            continue
        efforts = [e.get("reasoningEffort") for e in model.get("supportedReasoningEfforts") or []
                   if isinstance(e, Mapping)]
        default_effort = model.get("defaultReasoningEffort")
        options.append(ModelOption(model_id, str(model.get("displayName") or model_id),
                                   str(model.get("description") or ""), _sorted_efforts(efforts),
                                   default_effort if isinstance(default_effort, str) else None))
        if model.get("isDefault"):
            default = model_id
    return ModelList(tuple(options), default, SOURCE_CLI)


_AGY_EFFORT_ID = re.compile(r"(?P<base>.+)-(?P<effort>low|medium|high|xhigh|max)")
_AGY_EFFORT_NAME = re.compile(r"(?P<name>.+?) \((?P<label>[^)]+)\)")


def parse_agy_models(output: str) -> ModelList:
    """``agy models`` lines (``gemini-4-neon-high<TAB>Gemini 4 Neon (High)``), grouped per model.

    The effort is split off when both the id and the name carry it; the
    adapter joins them again for ``session/set_model``.
    """
    groups: dict[str, dict[str, Any]] = {}
    for line in output.splitlines():
        model_id, _, name = line.strip().partition("\t")
        model_id, name = model_id.strip(), name.strip() or model_id.strip()
        if not model_id or " " in model_id:  # "Fetching available models..."
            continue
        by_id, by_name = _AGY_EFFORT_ID.fullmatch(model_id), _AGY_EFFORT_NAME.fullmatch(name)
        if by_id and by_name and by_name["label"].lower() == by_id["effort"]:
            base, base_name, effort = by_id["base"], by_name["name"], by_id["effort"]
        else:
            base, base_name, effort = model_id, name, None
        group = groups.setdefault(base, {"name": base_name, "efforts": []})
        if effort:
            group["efforts"].append(effort)
    options = []
    for base, group in groups.items():
        efforts = _sorted_efforts(group["efforts"])
        default_effort = "high" if "high" in efforts else (efforts[-1] if efforts else None)
        options.append(ModelOption(base, group["name"], "", efforts, default_effort))
    return ModelList(tuple(options), None, SOURCE_CLI)


# ---------------------------------------------------------------- loaders

Loader = Callable[[Backend], Awaitable[ModelList]]


async def load_claude(backend: Backend) -> ModelList:
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    client = ClaudeSDKClient(options=ClaudeAgentOptions(
        cli_path=backend.command[0] if backend.command else None, cwd=str(Path.home()), setting_sources=[]))
    await client.connect()
    try:
        info = await client.get_server_info()
    finally:
        with suppress(Exception):
            await client.disconnect()
    return parse_claude_models((info or {}).get("models"))


async def load_codex(backend: Backend) -> ModelList:
    from . import __version__
    from .adapters.stdio_rpc import StdioRpcPeer

    async def no_request(method: str, params: dict[str, Any]) -> Any:
        raise RuntimeError(f"unexpected request {method}")

    peer = StdioRpcPeer([*backend.command, "app-server"], cwd=str(Path.home()), name="codex model/list",
                        on_notification=lambda method, params: None, on_request=no_request)
    await peer.start()
    try:
        await peer.request("initialize", {"clientInfo": {"name": "kumanda-bridge", "title": "kumanda",
                                                         "version": __version__}, "capabilities": None}, timeout=30)
        peer.notify("initialized")
        return parse_codex_models(await peer.request("model/list", {}, timeout=30))
    finally:
        await peer.close(grace=0.5)


async def load_antigravity(backend: Backend) -> ModelList:
    proc = await asyncio.create_subprocess_exec(
        *backend.command, "models", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, cwd=str(Path.home()))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), LOAD_TIMEOUT_SECONDS)
    except BaseException:
        with suppress(ProcessLookupError):
            proc.kill()
        raise
    if proc.returncode != 0:
        raise RuntimeError(f"agy models exited with {proc.returncode}")
    models = parse_agy_models(out.decode("utf-8", errors="replace"))
    if not models.models:
        raise RuntimeError("agy models listed nothing")
    return models


CLI_LOADERS: dict[str, Loader] = {CLAUDE_CODE: load_claude, CODEX_CLI: load_codex, ANTIGRAVITY: load_antigravity}


@dataclass
class _Entry:
    models: ModelList
    fetched_at: float


@dataclass
class ModelCatalog:
    """Model lists per backend id. Without loaders it only knows the built-in lists."""

    loaders: Mapping[str, Loader] = field(default_factory=dict)
    max_age: float = MAX_AGE_SECONDS
    timeout: float = LOAD_TIMEOUT_SECONDS
    _entries: dict[str, _Entry] = field(default_factory=dict)
    _running: dict[str, asyncio.Task[None]] = field(default_factory=dict)

    def get(self, backend_id: str) -> ModelList:
        entry = self._entries.get(backend_id)
        return entry.models if entry else KNOWN.get(backend_id, ModelList())

    def _stale(self, backend_id: str) -> bool:
        entry = self._entries.get(backend_id)
        return entry is None or time.monotonic() - entry.fetched_at > self.max_age

    async def _load(self, backend: Backend) -> None:
        try:
            models = await asyncio.wait_for(self.loaders[backend.id](backend), self.timeout)
        except Exception as e:  # keep what we had (or the known list) and try again later
            log.info("could not list %s models: %s", backend.id, e)
            previous = self._entries.get(backend.id)
            self._entries[backend.id] = _Entry(previous.models if previous else KNOWN.get(backend.id, ModelList()),
                                               time.monotonic() - self.max_age + 60)  # retry in a minute
            return
        self._entries[backend.id] = _Entry(models, time.monotonic())
        log.info("%s: %d model(s) listed", backend.id, len(models.models))

    def refresh(self, backends: Sequence[Backend], *, force: bool = False) -> list[asyncio.Task[None]]:
        """Start fetching stale lists of available backends; returns the running tasks."""
        tasks = []
        for backend in backends:
            if backend.id not in self.loaders or not backend.available:
                continue
            running = self._running.get(backend.id)
            if running is not None and not running.done():
                tasks.append(running)
                continue
            if force or self._stale(backend.id):
                task = asyncio.create_task(self._load(backend), name=f"models-{backend.id}")
                self._running[backend.id] = task
                tasks.append(task)
        return tasks

    async def refreshed(self, backends: Sequence[Backend], *, force: bool = False) -> None:
        tasks = self.refresh(backends, force=force)
        if tasks:
            await asyncio.wait(tasks)

    async def close(self) -> None:
        for task in self._running.values():
            task.cancel()
        for task in self._running.values():
            with suppress(BaseException):
                await task


def agents_json(statuses: Sequence[AgentStatus], catalog: ModelCatalog) -> list[dict[str, Any]]:
    """``initialize.agents``: each agent with its backends, and each backend with its models."""
    agents = []
    for status in statuses:
        agent = status.to_json()
        agent["backends"] = [{**b.to_json(), **catalog.get(b.id).to_json()} for b in status.all_backends()]
        agents.append(agent)
    return agents
