"""Test doubles for the Windows adapters. None of them has a method that changes anything."""
from __future__ import annotations

from smart_pc_diag.common.errors import WindowsApiError
from smart_pc_diag.windows.event_log import EventRecord
from smart_pc_diag.windows.processes import ProcessDetails, ProcessSample


class FakeWmi:
    """Answers queries by matching a key that appears in the WQL text."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.queries: list[tuple[str, str]] = []

    def query(self, wql: str, namespace: str = "root\\cimv2"):
        self.queries.append((wql, namespace))
        for key, answer in self.answers.items():
            if key in wql:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return []


class FakeEvents:
    def __init__(self, by_provider: dict[str, object] | None = None) -> None:
        self.by_provider = by_provider or {}
        self.calls: list[tuple] = []

    def query(self, log_name, provider, since_days, levels=None, event_ids=None):
        self.calls.append((log_name, provider, since_days, levels, event_ids))
        answer = self.by_provider.get(provider, [])
        if isinstance(answer, Exception):
            raise answer
        return answer


def event(provider: str, event_id: int, when: str = "2026-12-08T10:00:00+00:00",
          *props: str, log: str = "System") -> EventRecord:
    return EventRecord(log, provider, event_id, 2, when, tuple(props))


class FakePinger:
    def __init__(self, replies: dict[str, list[float | None]] | Exception) -> None:
        self.replies = replies
        self.calls: list[str] = []

    def ping(self, address: str, timeout_seconds: float):
        self.calls.append(address)
        if isinstance(self.replies, Exception):
            raise self.replies
        queue = self.replies.get(address, [None])
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeRegistry:
    def __init__(self, static: dict[str, list[str]] | None = None, fail: bool = False) -> None:
        self.static = static or {}
        self.fail = fail

    def static_dns_servers(self, adapter_guid: str) -> list[str]:
        if self.fail:
            raise WindowsApiError("registry locked")
        return self.static.get(adapter_guid, [])


class FakeProcessSource:
    def __init__(self, first, second, cpus=4, memory=16 * 1024 ** 3, details=None) -> None:
        self._samples = [first, second]
        self.cpus, self.memory = cpus, memory
        self._details = details or {}

    def sample(self):
        current = self._samples.pop(0) if len(self._samples) > 1 else self._samples[0]
        return {s.pid: s for s in current}

    def details(self, pid):
        return self._details.get(pid)

    def logical_cpu_count(self):
        return self.cpus

    def total_memory_bytes(self):
        return self.memory


def proc(pid: int, name: str, cpu_seconds: float, rss: int = 100 * 1024 ** 2) -> ProcessSample:
    return ProcessSample(pid, name, cpu_seconds, rss)


def details(exe: str) -> ProcessDetails:
    return ProcessDetails(exe, (exe, "--flag"), "PC\\alice")


class FakeHung:
    def __init__(self, pids=None, error: Exception | None = None) -> None:
        self.pids, self.error = set(pids or ()), error

    def hung_process_ids(self):
        if self.error:
            raise self.error
        return set(self.pids)
