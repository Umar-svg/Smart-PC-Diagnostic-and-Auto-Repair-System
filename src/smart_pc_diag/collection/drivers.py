"""Driver collector (FR-SCN-006, FR-SCN-007).

Lists Plug and Play devices whose ConfigManagerErrorCode is not zero, adds
each code's plain-language meaning and the installed driver version, and
reads recent driver-related events from the System log.
"""
from __future__ import annotations

import asyncio

from ..common.errors import WindowsApiError
from ..common.models import Category
from ..knowledge.error_codes import ErrorCodeCatalog
from ..windows.event_log import EventLogReader, EventRecord
from ..windows.wmi_client import WmiClient, as_int
from .base import in_thread
from .models import CollectionResult, DeviceProblem, DriverData

PROBLEM_DEVICE_QUERY = ("SELECT Name, PNPDeviceID, PNPClass, ConfigManagerErrorCode "
                        "FROM Win32_PnPEntity WHERE ConfigManagerErrorCode <> 0")
DRIVER_VERSION_QUERY = "SELECT DeviceID, DriverVersion FROM Win32_PnPSignedDriver"

# (provider, event IDs) in the System log that point at driver trouble.
# Matched by number so they work in any Windows language (NFR-POR-003).
DRIVER_EVENT_SOURCES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("Microsoft-Windows-Kernel-PnP", (219, 411)),   # driver failed to load / device problem at start
    ("Display", (4101,)),                           # display driver stopped responding and recovered
    ("Service Control Manager", (7026,)),           # boot/system-start driver failed to load
)


class DriverCollector:
    category = Category.DRIVERS

    def __init__(self, wmi: WmiClient, events: EventLogReader, catalog: ErrorCodeCatalog,
                 lookback_days: int) -> None:
        self._wmi = wmi
        self._events = events
        self._catalog = catalog
        self._lookback_days = lookback_days

    async def collect(self) -> CollectionResult:
        result = CollectionResult(Category.DRIVERS)
        devices, events = await asyncio.gather(self._devices(result), self._driver_events(result))
        result.data = DriverData(devices=devices, events=events)
        return result

    async def _devices(self, result: CollectionResult) -> list[DeviceProblem]:
        try:
            rows = await in_thread(self._wmi.query, PROBLEM_DEVICE_QUERY)
        except WindowsApiError as exc:
            result.add_problem(f"device list could not be read: {exc}")
            return []
        if not rows:
            return []
        versions: dict[str, str] = {}
        try:  # this query is slow, so it only runs when there is a problem device
            for row in await in_thread(self._wmi.query, DRIVER_VERSION_QUERY):
                if row.get("DeviceID") and row.get("DriverVersion"):
                    versions[str(row["DeviceID"]).upper()] = str(row["DriverVersion"])
        except WindowsApiError:
            pass  # versions shown as "unknown"
        devices = []
        for row in rows:
            code = as_int(row.get("ConfigManagerErrorCode"), 0) or 0
            device_id = str(row.get("PNPDeviceID") or "")
            devices.append(DeviceProblem(
                name=str(row.get("Name") or "Unknown device"),
                device_id=device_id,
                device_class=str(row.get("PNPClass") or ""),
                error_code=code,
                error_meaning=self._catalog.meaning(code),
                driver_version=versions.get(device_id.upper()),
            ))
        return sorted(devices, key=lambda d: (d.name.lower(), d.device_id))

    async def _driver_events(self, result: CollectionResult) -> list[EventRecord]:
        async def one(provider: str, ids: tuple[int, ...]) -> list[EventRecord]:
            try:
                return await in_thread(self._events.query, "System", provider,
                                       self._lookback_days, None, list(ids))
            except WindowsApiError as exc:
                result.add_problem(f"'{provider}' events could not be read: {exc}")
                return []
        batches = await asyncio.gather(*(one(p, ids) for p, ids in DRIVER_EVENT_SOURCES))
        return sorted((e for batch in batches for e in batch), key=lambda e: e.time_created)
