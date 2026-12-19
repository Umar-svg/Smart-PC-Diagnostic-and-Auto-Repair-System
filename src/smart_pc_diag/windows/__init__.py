"""Adapters around Windows APIs (WMI, Win32, Event Log, command-line tools).

Every call into Windows goes through a small interface defined here, so the
business logic can be unit-tested on any OS with fakes. Collectors and fix
commands receive these adapters through their constructors (dependency
injection).
"""
from .system_info import FakeSystemInfo, SystemInfo, WindowsSystemInfo

__all__ = ["FakeSystemInfo", "SystemInfo", "WindowsSystemInfo"]
