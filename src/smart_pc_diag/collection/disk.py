"""Disk collector (FR-SCN-003, 004, 005).

Reads volume sizes, SMART "predict failure" flags and recent disk/NTFS error
events. It also measures how much data sits in the configured temp folders
on each volume, so the diagnosis layer can tell "low space, temp clean-up
can help" apart from "low space, nothing to clean" (Table 12). Measuring
reads file sizes only, never file contents (NFR-SEC-003).
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Iterable

from ..common.errors import AccessDeniedError, WindowsApiError
from ..common.models import Category
from ..common.paths import drive_of, expand_folders
from ..config import DiskSettings
from ..windows.event_log import LEVEL_CRITICAL, LEVEL_ERROR, EventLogReader, EventRecord
from ..windows.wmi_client import WmiClient, as_int
from .base import in_thread
from .models import CollectionResult, DiskData, DiskHealth, VolumeInfo

log = logging.getLogger(__name__)

DISK_EVENT_PROVIDERS = ("disk", "Ntfs", "Microsoft-Windows-Ntfs")
_MAX_FILES_PER_FOLDER = 200_000   # stop counting after this many files (keeps scans fast)

VOLUME_QUERY = ("SELECT DeviceID, VolumeName, Size, FreeSpace FROM Win32_LogicalDisk "
                "WHERE DriveType = 3")
SMART_QUERY = "SELECT InstanceName, PredictFailure, Reason FROM MSStorageDriver_FailurePredictStatus"
DISK_MODEL_QUERY = "SELECT PNPDeviceID, Model FROM Win32_DiskDrive"


def folder_size_bytes(folder: str, max_files: int = _MAX_FILES_PER_FOLDER) -> int:
    """Total size of files under ``folder``. Unreadable entries are skipped."""
    total = 0
    counted = 0
    for root, _dirs, files in os.walk(folder, onerror=lambda _err: None, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
            counted += 1
            if counted >= max_files:
                return total
    return total


def temp_bytes_by_drive(folders: Iterable[str]) -> dict[str, int]:
    """Map drive ("C:") to the bytes held in the temp folders on that drive."""
    result: dict[str, int] = {}
    for folder in expand_folders(folders):
        drive = drive_of(folder)
        result[drive] = result.get(drive, 0) + folder_size_bytes(folder)
    return result


def _smart_key(instance_or_pnp_id: str) -> str:
    """SMART InstanceName is the disk's PNPDeviceID plus a "_0" suffix."""
    key = instance_or_pnp_id.upper()
    return key[:-2] if key.endswith("_0") else key


class DiskCollector:
    category = Category.DISK

    def __init__(self, wmi: WmiClient, events: EventLogReader, settings: DiskSettings,
                 temp_folders: Iterable[str]) -> None:
        self._wmi = wmi
        self._events = events
        self._settings = settings
        self._temp_folders = tuple(temp_folders)

    async def collect(self) -> CollectionResult:
        result = CollectionResult(Category.DISK)
        volumes, temp, health, events = await asyncio.gather(
            self._volumes(result), in_thread(temp_bytes_by_drive, self._temp_folders),
            self._health(result), self._disk_events(result))
        result.data = DiskData(
            volumes=[VolumeInfo(v.drive, v.label, v.total_bytes, v.free_bytes,
                                temp.get(v.drive.upper(), 0)) for v in volumes],
            health=health, events=events)
        return result

    async def _volumes(self, result: CollectionResult) -> list[VolumeInfo]:
        try:
            rows = await in_thread(self._wmi.query, VOLUME_QUERY)
        except WindowsApiError as exc:
            result.add_problem(f"volume sizes could not be read: {exc}")
            return []
        volumes = []
        for row in rows:
            total, free = as_int(row.get("Size")), as_int(row.get("FreeSpace"))
            if not row.get("DeviceID") or total is None or free is None or total <= 0:
                continue  # e.g. an empty card reader slot
            volumes.append(VolumeInfo(str(row["DeviceID"]), str(row.get("VolumeName") or ""),
                                      total, free, 0))
        return sorted(volumes, key=lambda v: v.drive)

    async def _health(self, result: CollectionResult) -> list[DiskHealth] | None:
        try:
            rows = await in_thread(self._wmi.query, SMART_QUERY, "root\\wmi")
        except AccessDeniedError:
            result.add_problem("disk health (SMART) needs administrator rights")
            return None
        except WindowsApiError as exc:
            # Many USB enclosures and RAID controllers expose no SMART data (AS-03).
            log.info("SMART status unavailable: %s", exc)
            return []
        try:
            models = {_smart_key(str(r.get("PNPDeviceID") or "")): str(r.get("Model") or "")
                      for r in await in_thread(self._wmi.query, DISK_MODEL_QUERY)}
        except WindowsApiError:
            models = {}
        health = []
        for row in rows:
            instance = str(row.get("InstanceName") or "")
            health.append(DiskHealth(
                instance=instance,
                model=models.get(_smart_key(instance)) or instance or "unknown disk",
                predict_failure=bool(row.get("PredictFailure")),
                reason_code=as_int(row.get("Reason"), 0) or 0,
            ))
        return health

    async def _disk_events(self, result: CollectionResult) -> list[EventRecord]:
        async def one(provider: str) -> list[EventRecord]:
            try:
                return await in_thread(self._events.query, "System", provider,
                                       self._settings.event_lookback_days,
                                       [LEVEL_CRITICAL, LEVEL_ERROR], None)
            except WindowsApiError as exc:
                result.add_problem(f"'{provider}' events could not be read: {exc}")
                return []
        batches = await asyncio.gather(*(one(p) for p in DISK_EVENT_PROVIDERS))
        return sorted((e for batch in batches for e in batch), key=lambda e: e.time_created)
