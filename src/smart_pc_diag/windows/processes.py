"""Process information through psutil (FR-SCN-009).

The collector needs two samples of every process's CPU time to compute its
average CPU use over the sampling window. ``ProcessSource`` returns plain
numbers, so the arithmetic lives in the collector and can be tested with
made-up samples.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ProcessSample:
    pid: int
    name: str
    cpu_seconds: float     # user + system CPU time used so far
    rss_bytes: int         # resident memory


@dataclass(frozen=True)
class ProcessDetails:
    """Extra details kept for processes we may later offer to end (FIX-PRC-01)."""

    exe: str | None
    cmdline: tuple[str, ...]
    username: str | None


class ProcessSource(Protocol):
    def sample(self) -> dict[int, ProcessSample]: ...

    def details(self, pid: int) -> ProcessDetails | None: ...

    def logical_cpu_count(self) -> int: ...

    def total_memory_bytes(self) -> int: ...


class PsutilProcessSource:
    def sample(self) -> dict[int, ProcessSample]:
        import psutil
        samples: dict[int, ProcessSample] = {}
        for proc in psutil.process_iter(["pid", "name"]):
            if proc.info["pid"] == 0:  # "System Idle Process" is not a real process
                continue
            try:
                times = proc.cpu_times()
                samples[proc.pid] = ProcessSample(
                    pid=proc.pid, name=proc.info["name"] or f"pid {proc.pid}",
                    cpu_seconds=float(times.user + times.system),
                    rss_bytes=int(proc.memory_info().rss),
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue  # exited, or protected system process
        return samples

    def details(self, pid: int) -> ProcessDetails | None:
        import psutil
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                return ProcessDetails(
                    exe=_safe(proc.exe), cmdline=tuple(_safe(proc.cmdline) or ()),
                    username=_safe(proc.username),
                )
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return None

    def logical_cpu_count(self) -> int:
        import psutil
        return psutil.cpu_count(logical=True) or 1

    def total_memory_bytes(self) -> int:
        import psutil
        return int(psutil.virtual_memory().total)


def _safe(getter):
    """Call a psutil getter, returning None when access is denied."""
    import psutil
    try:
        return getter()
    except (psutil.AccessDenied, OSError):
        return None
