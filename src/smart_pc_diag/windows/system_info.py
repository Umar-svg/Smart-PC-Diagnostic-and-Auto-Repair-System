"""Who is running the program and with what rights.

Windows-specific calls live behind the small ``SystemInfo`` interface so the
rest of the code (and the unit tests) never touch ``ctypes`` directly. On a
non-Windows machine the real class reports "not elevated", which is the safe
answer: privileged fixes stay blocked (FR-AUT-002).
"""
from __future__ import annotations

import getpass
import logging
import sys
from typing import Protocol

log = logging.getLogger(__name__)


class SystemInfo(Protocol):
    """What the application needs to know about the current session."""

    def is_admin(self) -> bool: ...

    def windows_user(self) -> str: ...


class WindowsSystemInfo:
    """Real implementation using the Windows shell32 API."""

    def is_admin(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except (AttributeError, OSError) as exc:
            log.warning("Could not check administrator rights, assuming none: %s", exc)
            return False

    def windows_user(self) -> str:
        try:
            return getpass.getuser()
        except (KeyError, OSError) as exc:  # getuser() can fail with no USERNAME set
            log.warning("Could not read the user name: %s", exc)
            return "unknown"


class FakeSystemInfo:
    """Test double with fixed answers."""

    def __init__(self, admin: bool = False, user: str = "tester") -> None:
        self._admin = admin
        self._user = user

    def is_admin(self) -> bool:
        return self._admin

    def windows_user(self) -> str:
        return self._user
