"""Finding windows that Windows reports as "Not Responding" (FR-SCN-008).

Uses the Win32 functions ``EnumWindows`` and ``IsHungAppWindow`` from
user32.dll, which is the same check the desktop uses to grey out a frozen
window.
"""
from __future__ import annotations

import sys
from typing import Protocol

from ..common.errors import WindowsApiError


class HungWindowDetector(Protocol):
    def hung_process_ids(self) -> set[int]:
        """IDs of processes that own at least one visible, hung top-level window."""
        ...


class Win32HungWindowDetector:
    def hung_process_ids(self) -> set[int]:
        if sys.platform != "win32":
            raise WindowsApiError("Hung-window detection is only available on Windows.")
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.IsHungAppWindow.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

        hung: set[int] = set()
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd: int, _lparam: int) -> bool:
            if user32.IsWindowVisible(hwnd) and user32.IsHungAppWindow(hwnd):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    hung.add(int(pid.value))
            return True  # keep enumerating

        if not user32.EnumWindows(callback_type(visit), 0):
            raise WindowsApiError("EnumWindows failed.")
        return hung
