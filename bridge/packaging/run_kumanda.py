"""PyInstaller entry point for kumanda.exe (tray app, --bridge, --uninstall)."""

from __future__ import annotations

import sys

from kumanda_desktop.entrypoint import main

if __name__ == "__main__":
    sys.exit(main())
