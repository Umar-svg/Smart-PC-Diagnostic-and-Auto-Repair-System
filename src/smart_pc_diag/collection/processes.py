"""Process collector (FR-SCN-008, FR-SCN-009).

CPU use is averaged over a sampling window (10 s by default):

    cpu % of total = (CPU seconds used during the window)
                     / (window length x number of logical CPUs) x 100

So a process keeping one core of an 8-core PC fully busy shows 12.5%, which
is what "80% of total CPU" in the SRS means. The 10-second wait is an
``await``, so the other categories are scanned during it.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from ..common.errors import WindowsApiError
from ..common.models import Category
from ..config import ProcessSettings
from ..windows.desktop import HungWindowDetector
from ..windows.event_log import LEVEL_ERROR, EventLogReader, EventRecord
from ..windows.processes import ProcessSample, ProcessSource
from .base import in_thread
from .models import CollectionResult, ProcessData, ProcessUsage

CRASH_EVENT_PROVIDER = "Application Error"
CRASH_EVENT_ID = 1000


def cpu_percent_of_total(before: ProcessSample, after: ProcessSample,
                         elapsed_seconds: float, cpu_count: int) -> float:
    if elapsed_seconds <= 0 or cpu_count <= 0:
        return 0.0
    used = max(0.0, after.cpu_seconds - before.cpu_seconds)  # never negative (PID reuse)
    return min(100.0, used / (elapsed_seconds * cpu_count) * 100.0)


class ProcessCollector:
    category = Category.PROCESSES

    def __init__(self, source: ProcessSource, hung_detector: HungWindowDetector,
                 events: EventLogReader, settings: ProcessSettings, lookback_days: int = 7,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._source = source
        self._hung_detector = hung_detector
        self._events = events
        self._settings = settings
        self._lookback_days = lookback_days
        self._sleep = sleep
        self._clock = clock

    async def collect(self) -> CollectionResult:
        result = CollectionResult(Category.PROCESSES)
        (usage, elapsed), hung_pids, crashes = await asyncio.gather(
            self._sample_usage(), self._hung_pids(result), self._crash_events(result))
        by_pid = {u.pid: u for u in usage}

        hung = []
        for pid in sorted(hung_pids):
            details = await in_thread(self._source.details, pid)
            base = by_pid.get(pid)
            hung.append(ProcessUsage(
                pid=pid, name=base.name if base else f"PID {pid}",
                cpu_percent=base.cpu_percent if base else 0.0,
                memory_percent=base.memory_percent if base else 0.0, hung=True,
                exe=details.exe if details else None,
                cmdline=details.cmdline if details else (),
                username=details.username if details else None,
            ))
        heavy = sorted(
            (u for u in usage
             if u.cpu_percent > self._settings.cpu_percent_threshold
             or u.memory_percent > self._settings.memory_percent_threshold),
            key=lambda u: (-u.cpu_percent, -u.memory_percent))
        result.data = ProcessData(sampling_seconds=elapsed, hung=hung, heavy=heavy, crashes=crashes)
        return result

    async def _sample_usage(self) -> tuple[list[ProcessUsage], float]:
        cpu_count = await in_thread(self._source.logical_cpu_count)
        total_memory = await in_thread(self._source.total_memory_bytes)
        first = await in_thread(self._source.sample)
        started = self._clock()
        await self._sleep(self._settings.sampling_seconds)
        second = await in_thread(self._source.sample)
        elapsed = self._clock() - started

        usage = []
        for pid, after in second.items():
            before = first.get(pid)
            if before is None or before.name != after.name:
                continue  # started during the window, or PID reused
            usage.append(ProcessUsage(
                pid=pid, name=after.name,
                cpu_percent=cpu_percent_of_total(before, after, elapsed, cpu_count),
                memory_percent=100.0 * after.rss_bytes / total_memory if total_memory else 0.0,
                hung=False,
            ))
        return usage, elapsed

    async def _hung_pids(self, result: CollectionResult) -> set[int]:
        try:
            return await in_thread(self._hung_detector.hung_process_ids)
        except WindowsApiError as exc:
            result.add_problem(f"not-responding check failed: {exc}")
            return set()

    async def _crash_events(self, result: CollectionResult) -> list[EventRecord]:
        try:
            return await in_thread(self._events.query, "Application", CRASH_EVENT_PROVIDER,
                                   self._lookback_days, [LEVEL_ERROR], [CRASH_EVENT_ID])
        except WindowsApiError as exc:
            result.add_problem(f"application crash events could not be read: {exc}")
            return []
