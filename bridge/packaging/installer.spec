# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the single-file per-user installer (kumanda-setup.exe)."""

from pathlib import Path

PACKAGING_DIR = Path(SPECPATH).resolve()
BRIDGE_DIR = PACKAGING_DIR.parent
BUILD_DIR = PACKAGING_DIR / "build"
PAYLOAD_ZIP = BUILD_DIR / "payload.zip"
ICON_PATH = BUILD_DIR / "kumanda.ico"

if not PAYLOAD_ZIP.is_file():
    raise SystemExit(f"payload.zip missing: {PAYLOAD_ZIP}. Run bridge/packaging/build.ps1 first.")

a = Analysis(
    [str(PACKAGING_DIR / "run_installer.py")],
    pathex=[str(BRIDGE_DIR)],
    binaries=[],
    datas=[(str(PAYLOAD_ZIP), ".")],
    hiddenimports=[
        "kumanda_desktop.installer",
        "tkinter",
        "tkinter.messagebox",
        "winreg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "kumanda_bridge",
        "kumanda_desktop.app",
        "kumanda_desktop.tray",
        "kumanda_desktop.runner",
        "kumanda_desktop.windows",
        "kumanda_desktop.qr_window",
        "PIL",
        "pystray",
        "fastapi",
        "uvicorn",
        "websockets",
        "claude_agent_sdk",
        "qrcode",
        "pytest",
        "_pytest",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="kumanda-setup",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)
