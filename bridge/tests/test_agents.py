import os
from pathlib import Path

import pytest

from kumanda_bridge.agents import (
    AVAILABLE,
    NOT_INSTALLED,
    NOT_LOGGED_IN,
    AgentRegistry,
    AgentStatus,
    Backend,
    antigravity_signed_in,
    check_agents,
    claude_signed_in,
    codex_signed_in,
    find_antigravity,
    find_codex,
    find_gemini,
    gemini_signed_in,
)
from kumanda_bridge.config import Config


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def no_desktop(home):
    return []


# ------------------------------------------------------------------- codex


def test_codex_search_order(tmp_path):
    appdata, home = tmp_path / "AppData", tmp_path / "home"
    env = {"APPDATA": str(appdata)}
    npm_exe = touch(appdata / "npm/node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/codex/codex.exe")
    desktop_exe = touch(tmp_path / "WindowsApps/OpenAI.Codex_26.1/app/resources/codex.exe")
    configured = touch(tmp_path / "custom/codex.exe")

    def find(configured_path=None, which=lambda name: None):
        return find_codex(configured_path, env=env, home=home, which=which, desktop=lambda h: [desktop_exe])

    assert find(str(configured)) == (str(configured), "config")
    assert find(which=lambda name: "X:/bin/codex.exe") == ("X:/bin/codex.exe", "path")
    assert find() == (str(npm_exe), "npm")
    npm_exe.unlink()
    assert find() == (str(desktop_exe), "desktop")
    desktop_exe.unlink()
    assert find() == (None, "none")


def test_codex_config_problems_are_reported(tmp_path):
    env, home = {}, tmp_path
    assert find_codex(str(tmp_path / "nope.exe"), env=env, home=home, desktop=no_desktop) == (None, "config_missing")
    if os.name == "nt":
        shim = touch(tmp_path / "codex.cmd")
        assert find_codex(str(shim), env=env, home=home, desktop=no_desktop) == (None, "config_batch")
        # An npm shim on PATH is skipped, not used.
        assert find_codex(None, env=env, home=home, which=lambda n: str(shim), desktop=no_desktop) == (None, "none")


# ------------------------------------------------------------------ gemini


def test_gemini_runs_its_script_with_node_directly(tmp_path):
    appdata = tmp_path / "AppData"
    script = touch(appdata / "npm/node_modules/@google/gemini-cli/bundle/gemini.js")
    node = touch(tmp_path / "nodejs/node.exe")
    which = {"node": str(node)}.get
    assert find_gemini(None, None, env={"APPDATA": str(appdata)}, which=which) == ((str(node), str(script)), "npm")
    # Found next to the gemini shim on PATH too.
    shim_dir = tmp_path / "other-npm"
    script2 = touch(shim_dir / "node_modules/@google/gemini-cli/bundle/gemini.js")
    which2 = {"node": str(node), "gemini": str(shim_dir / "gemini.cmd")}.get
    assert find_gemini(None, None, env={}, which=which2) == ((str(node), str(script2)), "npm")


def test_gemini_config_and_missing_node(tmp_path):
    script = touch(tmp_path / "gemini.js")
    exe = touch(tmp_path / "gemini.exe")
    node = touch(tmp_path / "node.exe")
    assert find_gemini(str(exe), None, env={}, which=lambda n: None) == ((str(exe),), "config")
    assert find_gemini(str(script), str(node), env={}, which=lambda n: None) == ((str(node), str(script)), "config")
    assert find_gemini(str(script), None, env={}, which=lambda n: None) == (None, "no_node")
    assert find_gemini(None, None, env={}, which=lambda n: None) == (None, "none")


# ------------------------------------------------------------- antigravity


def test_antigravity_search_order(tmp_path):
    home = tmp_path / "home"
    installed = touch(home / ".gemini/bin/agy.exe")
    configured = touch(tmp_path / "custom/agy.exe")
    assert find_antigravity(str(configured), home=home) == (str(configured), "config")
    assert find_antigravity(None, home=home, which=lambda n: "X:/agy.exe") == (str(installed), "installer")
    installed.unlink()
    assert find_antigravity(None, home=home, which=lambda n: "X:/agy.exe") == ("X:/agy.exe", "path")
    assert find_antigravity(None, home=home, which=lambda n: None) == (None, "none")
    assert find_antigravity(str(tmp_path / "nope.exe"), home=home) == (None, "config_missing")


def test_antigravity_sign_in_uses_the_credential_store_or_a_key():
    seen = []
    assert antigravity_signed_in({}, lambda target: seen.append(target) or True)
    assert seen == ["gemini:antigravity"]
    assert not antigravity_signed_in({}, lambda target: False)
    assert antigravity_signed_in({"GEMINI_API_KEY": "x"}, lambda target: False)


# ----------------------------------------------------------------- sign-in


def test_sign_in_checks(tmp_path):
    home = tmp_path
    assert not claude_signed_in({}, home)
    assert claude_signed_in({"ANTHROPIC_API_KEY": "x"}, home)
    touch(home / ".claude/.credentials.json")
    assert claude_signed_in({}, home)

    assert not codex_signed_in({}, home)
    assert codex_signed_in({"OPENAI_API_KEY": "x"}, home)
    touch(home / ".codex/auth.json")
    assert codex_signed_in({}, home)

    # Cached Google OAuth credentials do not count: that sign-in is refused now.
    touch(home / ".gemini/oauth_creds.json")
    assert not gemini_signed_in({}, home)
    assert gemini_signed_in({"GEMINI_API_KEY": "x"}, home)
    assert gemini_signed_in({"GOOGLE_GENAI_USE_VERTEXAI": "true"}, home)
    (home / ".gemini/.env").write_text("# keys\nGEMINI_API_KEY=abc\n", encoding="utf-8")
    assert gemini_signed_in({}, home)


# ---------------------------------------------------------------- statuses


@pytest.fixture
def machine(tmp_path):
    """Claude installed and signed in, Codex installed without sign-in, Gemini missing."""
    appdata, home = tmp_path / "AppData", tmp_path / "home"
    claude = touch(appdata / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
    touch(home / ".claude/.credentials.json")
    codex = touch(tmp_path / "desktop/codex.exe")
    return {"env": {"APPDATA": str(appdata)}, "home": home, "claude": claude, "codex": codex}


def test_each_agent_gets_a_status_and_a_reason(machine):
    statuses = check_agents(
        Config(),
        env=machine["env"],
        home=machine["home"],
        which=lambda name: None,
        desktop=lambda home: [machine["codex"]],
        credential=lambda target: False,
    )
    by_id = {s.id: s for s in statuses}
    assert [s.id for s in statuses] == ["claude", "codex", "gemini"]
    assert by_id["claude"].status == AVAILABLE
    assert by_id["claude"].command == (str(machine["claude"]),)
    assert by_id["codex"].status == NOT_LOGGED_IN and "codex login" in by_id["codex"].message
    assert by_id["gemini"].status == NOT_INSTALLED and "npm" in by_id["gemini"].message
    assert by_id["codex"].to_json() == {
        "id": "codex",
        "title": "Codex",
        "status": "not_logged_in",
        "message": by_id["codex"].message,
        "defaultBackend": "codex-cli",
        "backends": [{"id": "codex-cli", "title": "Codex CLI", "status": "not_logged_in",
                      "message": by_id["codex"].message}],
    }
    assert [b.id for b in by_id["gemini"].all_backends()] == ["gemini-cli", "antigravity"]


def test_gemini_takes_the_status_of_its_best_backend(machine):
    agy = touch(machine["home"] / ".gemini/bin/agy.exe")
    statuses = check_agents(Config(), env=machine["env"], home=machine["home"], which=lambda name: None,
                            desktop=lambda home: [], credential=lambda target: target == "gemini:antigravity")
    gemini = next(s for s in statuses if s.id == "gemini")
    assert gemini.status == AVAILABLE and gemini.command == (str(agy),)
    assert gemini.backend().id == "antigravity"
    assert gemini.backend("gemini-cli").status == NOT_INSTALLED
    assert gemini.backend("nope") is None
    assert gemini.to_json()["defaultBackend"] == "antigravity"
    # Not signed in: the agent says so instead of "not installed".
    statuses = check_agents(Config(), env=machine["env"], home=machine["home"], which=lambda name: None,
                            desktop=lambda home: [], credential=lambda target: False)
    gemini = next(s for s in statuses if s.id == "gemini")
    assert gemini.status == NOT_LOGGED_IN and "agy" in gemini.message


def test_single_backend_agents_wrap_themselves():
    status = AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",))
    assert status.backend() == Backend("claude-code", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",))


def test_registry_caches_statuses():
    calls = []

    def check(config):
        calls.append(1)
        return [AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır")]

    registry = AgentRegistry(Config(), check)
    assert registry.get("claude").available
    registry.statuses()
    assert len(calls) == 1
    registry.statuses(fresh=True)
    assert len(calls) == 2
    assert registry.get("gemini") is None
