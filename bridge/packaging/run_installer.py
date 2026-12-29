"""PyInstaller entry point for kumanda-setup.exe (stdlib-only per-user installer)."""

from __future__ import annotations

import sys

from kumanda_desktop.installer import main

if __name__ == "__main__":
    sys.exit(main())
