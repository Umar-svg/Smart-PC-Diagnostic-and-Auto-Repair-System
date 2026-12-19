"""Devices and drivers for FIX-DRV-01 and FIX-DRV-02.

* Device state is read through WMI (Win32_PnPEntity, Win32_PnPSignedDriver).
* Devices are turned off and on with ``pnputil /disable-device`` and
  ``/enable-device`` (Windows 10 2004 and later).
* Driver packages in the driver store are listed with the built-in
  ``Get-WindowsDriver`` cmdlet, whose property names do not depend on the
  display language.
* A specific driver package is installed for a device with the SetupAPI
  function ``UpdateDriverForPlugAndPlayDevicesW`` (newdev.dll) using the
  FORCE flag, which is what "Roll Back Driver" in Device Manager amounts to.
"""
from __future__ import annotations

import ntpath
import sys
from dataclasses import dataclass
from typing import Any, Protocol

from ..common.errors import WindowsApiError
from .commands import REBOOT_REQUIRED_EXIT_CODE, run_powershell, run_tool
from .powershell import parse_json_output
from .wmi_client import WmiClient, as_int, escape_wql_string

DISABLED_CODE = 22
_INSTALLFLAG_FORCE = 0x00000001


@dataclass(frozen=True)
class DeviceState:
    device_id: str
    exists: bool
    error_code: int = 0
    name: str = ""
    device_class: str = ""

    @property
    def enabled(self) -> bool:
        return self.exists and self.error_code != DISABLED_CODE


@dataclass(frozen=True)
class InstalledDriver:
    device_id: str
    inf_name: str            # published name in C:\Windows\INF, e.g. oem42.inf
    version: str
    hardware_id: str


@dataclass(frozen=True)
class DriverPackage:
    published_name: str      # oem42.inf
    inf_path: str            # full path in the driver store (FileRepository)
    version: str


def version_key(version: str) -> tuple[int, ...]:
    """'31.0.15.3623' -> (31, 0, 15, 3623); non-numeric parts count as 0."""
    parts = []
    for part in str(version).split("."):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    return tuple(parts)


class DeviceControl(Protocol):
    def device_state(self, device_id: str) -> DeviceState: ...

    def devices_of_class(self, device_class: str) -> list[DeviceState]: ...

    def set_device_enabled(self, device_id: str, enabled: bool) -> bool:
        """Returns True when Windows says a restart is needed."""
        ...

    def installed_driver(self, device_id: str) -> InstalledDriver | None: ...

    def driver_packages(self) -> list[DriverPackage]: ...

    def package_for(self, published_name: str) -> DriverPackage | None: ...

    def install_driver(self, hardware_id: str, inf_path: str) -> bool:
        """Force-install a package for matching devices; True when a restart is needed."""
        ...


def check_device_id(device_id: str) -> str:
    if not device_id or len(device_id) > 512 or any(ch in device_id for ch in "\r\n\0\"'"):
        raise WindowsApiError(f"Refusing to use the device ID {device_id!r}.")
    return device_id


def _state_from_row(device_id: str, row: dict[str, Any]) -> DeviceState:
    return DeviceState(device_id=str(row.get("PNPDeviceID") or device_id), exists=True,
                       error_code=as_int(row.get("ConfigManagerErrorCode"), 0) or 0,
                       name=str(row.get("Name") or ""), device_class=str(row.get("PNPClass") or ""))


class WindowsDeviceControl:
    def __init__(self, wmi: WmiClient, timeout_seconds: float = 120.0) -> None:
        self._wmi = wmi
        self._timeout = timeout_seconds

    def device_state(self, device_id: str) -> DeviceState:
        rows = self._wmi.query(
            "SELECT PNPDeviceID, Name, PNPClass, ConfigManagerErrorCode FROM Win32_PnPEntity "
            f"WHERE PNPDeviceID = '{escape_wql_string(check_device_id(device_id))}'")
        return _state_from_row(device_id, rows[0]) if rows else DeviceState(device_id, exists=False)

    def devices_of_class(self, device_class: str) -> list[DeviceState]:
        rows = self._wmi.query(
            "SELECT PNPDeviceID, Name, PNPClass, ConfigManagerErrorCode FROM Win32_PnPEntity "
            f"WHERE PNPClass = '{escape_wql_string(device_class)}'")
        return [_state_from_row("", row) for row in rows]

    def set_device_enabled(self, device_id: str, enabled: bool) -> bool:
        switch = "/enable-device" if enabled else "/disable-device"
        result = run_tool("pnputil", [switch, check_device_id(device_id)], self._timeout,
                          ok_exit_codes=(0, REBOOT_REQUIRED_EXIT_CODE))
        return result.exit_code == REBOOT_REQUIRED_EXIT_CODE

    def installed_driver(self, device_id: str) -> InstalledDriver | None:
        rows = self._wmi.query(
            "SELECT DeviceID, InfName, DriverVersion, HardWareID FROM Win32_PnPSignedDriver "
            f"WHERE DeviceID = '{escape_wql_string(check_device_id(device_id))}'")
        if not rows or not rows[0].get("InfName"):
            return None
        row = rows[0]
        return InstalledDriver(device_id, str(row["InfName"]), str(row.get("DriverVersion") or ""),
                               str(row.get("HardWareID") or ""))

    def driver_packages(self) -> list[DriverPackage]:
        output = run_powershell(
            "$d = Get-WindowsDriver -Online -All | Where-Object { $_.Driver -like 'oem*.inf' } | "
            "Select-Object Driver, OriginalFileName, Version; "
            "ConvertTo-Json -InputObject @($d) -Compress", self._timeout).stdout
        packages = []
        for item in parse_json_output(output):
            if isinstance(item, dict) and item.get("Driver") and item.get("OriginalFileName"):
                packages.append(DriverPackage(str(item["Driver"]), str(item["OriginalFileName"]),
                                              str(item.get("Version") or "")))
        return packages

    def package_for(self, published_name: str) -> DriverPackage | None:
        for package in self.driver_packages():
            if package.published_name.lower() == published_name.lower():
                return package
        return None

    def install_driver(self, hardware_id: str, inf_path: str) -> bool:
        if sys.platform != "win32":
            raise WindowsApiError("Driver installation is only available on Windows.")
        import ctypes
        from ctypes import wintypes
        newdev = ctypes.WinDLL("newdev.dll", use_last_error=True)
        update = newdev.UpdateDriverForPlugAndPlayDevicesW
        update.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                           ctypes.POINTER(wintypes.BOOL)]
        update.restype = wintypes.BOOL
        reboot = wintypes.BOOL(False)
        if not update(None, hardware_id, inf_path, _INSTALLFLAG_FORCE, ctypes.byref(reboot)):
            raise WindowsApiError(f"Installing {ntpath.basename(inf_path)} failed "
                                  f"(Windows error {ctypes.get_last_error()}).")
        return bool(reboot.value)
