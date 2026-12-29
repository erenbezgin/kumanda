# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the kumanda desktop + bridge onedir bundle (kumanda.exe)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

PACKAGING_DIR = Path(SPECPATH).resolve()
BRIDGE_DIR = PACKAGING_DIR.parent
ICON_PATH = PACKAGING_DIR / "build" / "kumanda.ico"

datas = [
    (str(BRIDGE_DIR / "config.example.toml"), "."),
    (str(BRIDGE_DIR / "kumanda_bridge" / "static"), "kumanda_bridge/static"),
]
datas += collect_data_files("claude_agent_sdk")
# The terminal: conpty.dll and OpenConsole.exe next to the winpty module.
datas += collect_data_files("winpty", include_py_files=False)
binaries = collect_dynamic_libs("winpty")

hiddenimports = [
    "pystray._win32",
    "PIL.Image",
    "PIL.ImageDraw",
    "qrcode",
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "winreg",
    "winpty",
    *collect_submodules("kumanda_bridge"),
    *collect_submodules("kumanda_desktop"),
    *collect_submodules("uvicorn.logging"),
    *collect_submodules("uvicorn.loops"),
    *collect_submodules("uvicorn.protocols"),
    *collect_submodules("uvicorn.lifespan"),
    *collect_submodules("claude_agent_sdk"),
    *collect_submodules("anyio"),
]

a = Analysis(
    [str(PACKAGING_DIR / "run_kumanda.py")],
    pathex=[str(BRIDGE_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="kumanda",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="kumanda",
)
