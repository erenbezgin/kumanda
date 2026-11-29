"""AŞAMA 0 spike: claude-agent-sdk Windows smoke test.

Uygulama kodu değil; FINDINGS.md'deki bulguları tekrar üretmek için.

Kurulum (gömülü CLI'lı ~170 MB wheel yerine küçük sdist):
    python -m venv .venv
    .venv\\Scripts\\python -m pip install claude-agent-sdk --no-binary claude-agent-sdk

Çalıştırma:
    .venv\\Scripts\\python -X utf8 spikes\\claude_sdk_smoke.py

CLI yolu CLAUDE_CLI_PATH ortam değişkeniyle değiştirilebilir.

Testler:
  0) cli_path verilmeden -> Windows'ta .cmd shim reddi / CLINotFoundError beklenir.
  1) Zararsız prompt ("merhaba de") -> mesaj akışı.
  2) can_use_tool ile izin isteği yakalama (Write isteği REDDEDİLİR, dosya oluşmaz).
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    query,
)
from claude_agent_sdk.types import PermissionResultDeny

# npm kurulumunun içindeki native CLI (claude.cmd shim'i değil).
DEFAULT_CLI = (
    Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
)
CLI_PATH = Path(os.environ.get("CLAUDE_CLI_PATH", DEFAULT_CLI))


def show(msg):
    name = type(msg).__name__
    if isinstance(msg, AssistantMessage):
        for b in msg.content:
            if isinstance(b, TextBlock):
                print(f"  [{name}] text: {b.text!r}")
            elif isinstance(b, ToolUseBlock):
                print(f"  [{name}] tool_use: {b.name} {b.input}")
    elif isinstance(msg, ResultMessage):
        print(f"  [{name}] subtype={msg.subtype} is_error={msg.is_error} turns={msg.num_turns}")
    elif isinstance(msg, SystemMessage):
        print(f"  [{name}] subtype={msg.subtype}")
    else:
        print(f"  [{name}]")


async def test_default_discovery(workdir: Path):
    print("== TEST 0: cli_path verilmeden (varsayilan CLI arama)")
    opts = ClaudeAgentOptions(cwd=str(workdir), max_turns=1, allowed_tools=[])
    try:
        async for msg in query(prompt="Sadece 'merhaba' de.", options=opts):
            show(msg)
    except Exception as e:  # beklenen: .cmd reddi veya CLI bulunamadi
        print(f"  HATA ({type(e).__name__}): {str(e).splitlines()[0]}")


async def test_hello(workdir: Path):
    print("== TEST 1: merhaba (cli_path = native claude.exe)")
    opts = ClaudeAgentOptions(
        cwd=str(workdir), max_turns=1, allowed_tools=[], cli_path=str(CLI_PATH)
    )
    async for msg in query(prompt="Sadece 'merhaba' de.", options=opts):
        show(msg)


async def test_permission(workdir: Path):
    print("== TEST 2: can_use_tool yakalama")
    captured = []

    async def can_use_tool(tool_name, tool_input, context):
        captured.append(tool_name)
        print(f"  >> ONAY ISTEGI yakalandi: {tool_name}")
        return PermissionResultDeny(message="Test: kullanici reddetti.", interrupt=True)

    opts = ClaudeAgentOptions(
        cwd=str(workdir),
        max_turns=2,
        permission_mode="default",
        can_use_tool=can_use_tool,
        cli_path=str(CLI_PATH),
    )
    async with ClaudeSDKClient(options=opts) as client:
        await client.query("hello.txt adinda bir dosyaya 'selam' yaz. Write aracini kullan.")
        async for msg in client.receive_response():
            show(msg)
    print(f"  yakalanan onaylar: {captured}")
    print(f"  dosya olustu mu: {(workdir / 'hello.txt').exists()}")


async def main():
    print(sys.version, sys.platform)
    print(f"CLI_PATH: {CLI_PATH} (exists={CLI_PATH.exists()})")
    with tempfile.TemporaryDirectory(prefix="kumanda-spike-") as d:
        workdir = Path(d)
        await test_default_discovery(workdir)
        await test_hello(workdir)
        await test_permission(workdir)


if __name__ == "__main__":
    asyncio.run(main())
