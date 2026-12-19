"""Ending and restarting a program for FIX-PRC-01 (psutil).

A process is identified by its PID *and* its start time. Windows reuses PIDs,
so without the start time the fix could end the wrong program if the hung
one closed by itself in the meantime.
"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from typing import Protocol

from ..common.errors import AccessDeniedError, WindowsApiError

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str
    exe: str | None
    cmdline: tuple[str, ...]
    cwd: str | None
    create_time: float
    username: str | None


class ProcessControl(Protocol):
    def process_info(self, pid: int) -> ProcessInfo | None: ...
    def is_running(self, pid: int, create_time: float) -> bool: ...
    def end_process(self, pid: int, create_time: float, timeout_seconds: float) -> None: ...
    def start_process(self, exe: str, args: list[str], cwd: str | None) -> int: ...


class PsutilProcessControl:
    def process_info(self, pid: int) -> ProcessInfo | None:
        import psutil
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                return ProcessInfo(pid, proc.name(), _maybe(proc.exe), tuple(_maybe(proc.cmdline) or ()),
                                   _maybe(proc.cwd), proc.create_time(), _maybe(proc.username))
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return None

    def is_running(self, pid: int, create_time: float) -> bool:
        info = self.process_info(pid)
        return info is not None and abs(info.create_time - create_time) < 0.01

    def end_process(self, pid: int, create_time: float, timeout_seconds: float) -> None:
        import psutil
        if not self.is_running(pid, create_time):
            return   # already gone: nothing to do
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            try:
                proc.wait(timeout=timeout_seconds)
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=timeout_seconds)
        except psutil.NoSuchProcess:
            return
        except psutil.AccessDenied as exc:
            raise AccessDeniedError(f"Windows refused to end PID {pid}.") from exc
        except psutil.TimeoutExpired as exc:
            raise WindowsApiError(f"PID {pid} did not end within {timeout_seconds:.0f} s.") from exc

    def start_process(self, exe: str, args: list[str], cwd: str | None) -> int:
        flags = (_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
        try:
            proc = subprocess.Popen([exe, *args], cwd=cwd or None, creationflags=flags,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, close_fds=True)
        except OSError as exc:
            raise WindowsApiError(f"Could not start {exe}: {exc}") from exc
        return proc.pid


def _maybe(getter):
    import psutil
    try:
        return getter()
    except (psutil.AccessDenied, OSError):
        return None
