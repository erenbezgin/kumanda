"""Find and close top-level windows by title (test cleanup on Windows).

Tests that open a project folder in an IDE (``ide/open``) close that IDE
window again at the end, matching on the throwaway folder's unique name in
the window title (VS Code: ``<folder> - Visual Studio Code``).

    python scripts\\windows.py list [TEXT]
    python scripts\\windows.py close TEXT
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

WM_CLOSE = 0x0010


def windows(containing: str = "") -> list[tuple[int, str]]:
    """Visible top-level windows whose title contains ``containing`` (case-insensitive)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[tuple[int, str]] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if containing.lower() in buffer.value.lower():
                found.append((hwnd, buffer.value))
        return True

    user32.EnumWindows(callback_type(callback), 0)
    return found


def close_windows(containing: str, timeout: float = 10.0) -> list[str]:
    """Ask every window whose title contains ``containing`` to close; returns their titles.

    ``containing`` must be specific (a unique folder name), never empty.
    """
    if len(containing) < 6:
        raise ValueError("title text too short to close windows safely")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    closed = [title for hwnd, title in windows(containing) if user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)]
    deadline = time.monotonic() + timeout
    while windows(containing) and time.monotonic() < deadline:
        time.sleep(0.3)
    return closed


if __name__ == "__main__":
    if sys.argv[1] == "list":
        for hwnd, title in windows(sys.argv[2] if len(sys.argv) > 2 else ""):
            print(hwnd, title)
    elif sys.argv[1] == "close":
        print(close_windows(sys.argv[2]))
