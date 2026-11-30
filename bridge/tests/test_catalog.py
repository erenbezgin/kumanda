import asyncio

from kumanda_bridge.agents import AVAILABLE, NOT_INSTALLED, AgentStatus, Backend, agent_from_backends
from kumanda_bridge.catalog import (
    KNOWN,
    ModelCatalog,
    ModelList,
    ModelOption,
    agents_json,
    parse_agy_models,
    parse_claude_models,
    parse_codex_models,
)

AGY_OUTPUT = """Fetching available models...
gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)
gemini-4-neon-medium\tGemini 4 Neon (Medium)
gemini-4-neon-low\tGemini 4 Neon (Low)
gemini-pro-orchestrator\tOrchestrator (Carbon)
gemini-3.8-flash-low\tGemini 3.8 Flash (Low)
gpt-oss-120b-medium\tGPT-OSS 120B (Medium)
"""


def test_agy_models_are_grouped_with_their_efforts():
    models = parse_agy_models(AGY_OUTPUT)
    assert models.source == "cli"
    by_id = {m.id: m for m in models.models}
    assert list(by_id) == ["gemini-4-neon", "gemini-pro-orchestrator", "gemini-3.8-flash", "gpt-oss-120b"]
    neon = by_id["gemini-4-neon"]
    assert (neon.name, neon.efforts, neon.default_effort) == ("Gemini 4 Neon", ("low", "medium", "high", "xhigh"), "high")
    # "Carbon" is not an effort: the model is kept whole.
    assert by_id["gemini-pro-orchestrator"].efforts == () and by_id["gemini-pro-orchestrator"].name == "Orchestrator (Carbon)"
    assert by_id["gemini-3.8-flash"].default_effort == "low"
    assert by_id["gpt-oss-120b"].efforts == ("medium",)


def test_claude_models_from_initialize():
    models = parse_claude_models([
        {"value": "default", "displayName": "Default (recommended)", "supportsEffort": True,
         "supportedEffortLevels": ["low", "high"]},
        {"value": "opus", "displayName": "Opus 5.5", "description": "For complex work", "supportsEffort": True,
         "supportedEffortLevels": ["max", "low", "medium", "high", "xhigh"]},
        {"value": "claude-haiku-4-5-20251001", "displayName": "Haiku 4.5", "supportsThinkingOff": True},
        "junk",
    ])
    assert [m.id for m in models.models] == ["opus", "claude-haiku-4-5-20251001"]
    assert models.models[0].efforts == ("low", "medium", "high", "xhigh", "max")
    assert models.models[1].efforts == ()
    assert models.default_model is None


def test_codex_models_from_model_list():
    models = parse_codex_models({"data": [
        {"id": "gpt-6-luna", "model": "gpt-6-luna", "displayName": "GPT-6-Luna", "isDefault": True,
         "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "ultra"}],
         "defaultReasoningEffort": "medium"},
        {"id": "secret", "model": "secret", "hidden": True},
    ]})
    assert [m.id for m in models.models] == ["gpt-6-luna"]
    assert models.default_model == "gpt-6-luna"
    assert models.models[0].efforts == ("low", "ultra") and models.models[0].default_effort == "medium"


def test_catalog_uses_known_lists_until_a_cli_answers_and_after_it_fails():
    calls = []
    listed = ModelList((ModelOption("x", "X"),), None, "cli")

    async def ok(backend):
        calls.append(backend.id)
        return listed

    async def broken(backend):
        raise RuntimeError("no network")

    async def go():
        catalog = ModelCatalog(loaders={"antigravity": ok, "codex-cli": broken})
        agy = Backend("antigravity", "Antigravity", AVAILABLE, "Hazır", ("agy.exe",))
        codex = Backend("codex-cli", "Codex CLI", AVAILABLE, "Hazır", ("codex.exe",))
        missing = Backend("claude-code", "Claude Code", NOT_INSTALLED, "yok")
        assert catalog.get("antigravity") == KNOWN["antigravity"]
        await catalog.refreshed([agy, codex, missing])
        assert catalog.get("antigravity") is listed
        assert catalog.get("codex-cli") == KNOWN["codex-cli"]
        await catalog.refreshed([agy])  # fresh: not asked again
        assert calls == ["antigravity"]
        await catalog.refreshed([agy], force=True)
        assert calls == ["antigravity", "antigravity"]
        assert catalog.get("unknown-backend") == ModelList()

    asyncio.run(go())


def test_agents_json_adds_models_to_each_backend():
    catalog = ModelCatalog()
    statuses = [
        AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",)),
        agent_from_backends("gemini", [Backend("gemini-cli", "Gemini CLI", NOT_INSTALLED, "yok"),
                                       Backend("antigravity", "Antigravity (agy)", AVAILABLE, "Hazır")]),
    ]
    claude, gemini = agents_json(statuses, catalog)
    assert claude["backends"][0]["id"] == "claude-code"
    assert claude["backends"][0]["modelsSource"] == "known"
    assert {"id": "opus", "name": "Opus", "description": "Karmaşık işler ve günlük kullanım",
            "efforts": ["low", "medium", "high", "xhigh", "max"], "defaultEffort": None} in claude["backends"][0]["models"]
    assert gemini["defaultBackend"] == "antigravity"
    assert gemini["backends"][0]["models"][0]["efforts"] == []
