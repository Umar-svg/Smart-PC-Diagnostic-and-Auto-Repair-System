"""Reading the Windows Event Log (FR-SCN-005, FR-SCN-007).

Events are matched by provider name and numeric event ID, never by message
text, so the tool works on Windows installations in any display language
(NFR-POR-003). Only the first few insertion strings ("properties") of an
event are kept, for example the name of a crashed application.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..common.errors import WindowsApiError
from .powershell import quote, run_json

LEVEL_CRITICAL = 1
LEVEL_ERROR = 2
LEVEL_WARNING = 3


@dataclass(frozen=True)
class EventRecord:
    log_name: str
    provider: str
    event_id: int
    level: int
    time_created: str             # UTC ISO 8601
    properties: tuple[str, ...] = field(default_factory=tuple)


class EventLogReader(Protocol):
    def query(self, log_name: str, provider: str, since_days: int,
              levels: list[int] | None = None,
              event_ids: list[int] | None = None) -> list[EventRecord]:
        """Events from one provider within the last ``since_days`` days."""
        ...


def build_query_script(log_name: str, provider: str, since_days: int,
                       levels: list[int] | None, event_ids: list[int] | None) -> str:
    """PowerShell for one provider. Kept separate so it can be unit-tested."""
    if since_days < 1:
        raise WindowsApiError("since_days must be at least 1.")
    filters = [f"LogName={quote(log_name)}", f"ProviderName={quote(provider)}",
               f"StartTime=(Get-Date).AddDays(-{int(since_days)})"]
    if levels:
        filters.append("Level=" + ",".join(str(int(v)) for v in levels))
    if event_ids:
        filters.append("Id=" + ",".join(str(int(v)) for v in event_ids))
    return (
        "$events = Get-WinEvent -FilterHashtable @{" + "; ".join(filters) + "}"
        " -MaxEvents 500 -ErrorAction SilentlyContinue | Select-Object"
        " ProviderName, Id, Level,"
        " @{n='TimeCreated';e={$_.TimeCreated.ToUniversalTime().ToString('o')}},"
        " @{n='Data';e={@($_.Properties | Select-Object -First 4 |"
        " ForEach-Object { [string]$_.Value })}};"
        " ConvertTo-Json -InputObject @($events) -Depth 3 -Compress"
    )


def parse_events(log_name: str, raw: Any) -> list[EventRecord]:
    """Turn PowerShell's JSON into EventRecords, skipping malformed items."""
    items = raw if isinstance(raw, list) else [raw]
    records: list[EventRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            records.append(EventRecord(
                log_name=log_name,
                provider=str(item["ProviderName"]),
                event_id=int(item["Id"]),
                level=int(item.get("Level") or 0),
                time_created=_normalise_time(str(item["TimeCreated"])),
                properties=tuple(clean_text(v) for v in (item.get("Data") or [])),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return records


def clean_text(value: Any) -> str:
    """Collapse line breaks and runs of spaces into single spaces.

    Some events store lists with Windows line breaks (event 7026 lists the
    drivers that failed, one per line). Printed raw, the carriage return
    sends the cursor back to the start of the line and garbles the output.
    """
    return " ".join(str(value).split())


def _normalise_time(text: str) -> str:
    """.NET 'o' format has 7 fractional digits and 'Z'; store as +00:00 seconds."""
    from datetime import datetime, timezone
    head = text.rstrip("Z").split(".")[0]
    moment = datetime.fromisoformat(head).replace(tzinfo=timezone.utc)
    return moment.isoformat()


class PowerShellEventLogReader:
    """Real implementation using ``Get-WinEvent``."""

    def __init__(self, timeout_seconds: float = 30.0) -> None:
        self._timeout = timeout_seconds

    def query(self, log_name: str, provider: str, since_days: int,
              levels: list[int] | None = None,
              event_ids: list[int] | None = None) -> list[EventRecord]:
        script = build_query_script(log_name, provider, since_days, levels, event_ids)
        return parse_events(log_name, run_json(script, self._timeout))
