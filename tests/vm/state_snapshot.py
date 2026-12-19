"""Record and compare the parts of Windows the tool may touch (read-only; safe anywhere).

Used for two acceptance criteria in SRS Table 33:
* FR-SCN-014: take a snapshot, run a scan, take another, compare -> no differences.
* NFR-REL-001: take a snapshot, apply a fix, undo it, take another, compare -> no differences.

Usage (from the project folder, Windows):
    python tests\\vm\\state_snapshot.py save before.json
    python tests\\vm\\state_snapshot.py save after.json
    python tests\\vm\\state_snapshot.py compare before.json after.json

``compare`` exits with 0 when the two snapshots match and 1 when they differ.
Nothing is changed by this script: it only reads WMI, the registry and file lists.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from smart_pc_diag.common.paths import expand_folders  # noqa: E402
from smart_pc_diag.config import load_config  # noqa: E402
from smart_pc_diag.windows.registry import WinRegRegistryReader  # noqa: E402
from smart_pc_diag.windows.wmi_client import WindowsWmiClient, as_list  # noqa: E402


def capture() -> dict:
    wmi = WindowsWmiClient()
    registry = WinRegRegistryReader()
    config = load_config()

    adapters = {}
    names = {r.get("InterfaceIndex"): r for r in wmi.query(
        "SELECT InterfaceIndex, NetConnectionID, NetEnabled FROM Win32_NetworkAdapter "
        "WHERE NetConnectionID IS NOT NULL")}
    for row in wmi.query("SELECT InterfaceIndex, SettingID, DNSServerSearchOrder, DHCPEnabled "
                         "FROM Win32_NetworkAdapterConfiguration"):
        named = names.get(row.get("InterfaceIndex"))
        if not named:
            continue
        guid = str(row.get("SettingID") or "")
        adapters[str(named["NetConnectionID"])] = {
            "enabled": bool(named.get("NetEnabled")),
            "dhcp": bool(row.get("DHCPEnabled")),
            "dns": [str(s) for s in as_list(row.get("DNSServerSearchOrder"))],
            "static_dns": registry.static_dns_servers(guid) if guid else [],
        }

    devices = {str(r["PNPDeviceID"]): {"name": r.get("Name"), "code": r.get("ConfigManagerErrorCode")}
               for r in wmi.query("SELECT PNPDeviceID, Name, ConfigManagerErrorCode FROM Win32_PnPEntity")
               if r.get("PNPDeviceID")}
    drivers = {str(r["DeviceID"]): {"inf": r.get("InfName"), "version": r.get("DriverVersion")}
               for r in wmi.query("SELECT DeviceID, InfName, DriverVersion FROM Win32_PnPSignedDriver")
               if r.get("DeviceID")}

    temp_files = {}
    for folder in expand_folders(config.remediation.temp_folders):
        for root, _dirs, files in os.walk(folder, onerror=lambda _e: None):
            for name in files:
                path = os.path.join(root, name)
                try:
                    info = os.lstat(path)
                except OSError:
                    continue
                temp_files[path] = [info.st_size, int(info.st_mtime)]
    return {"adapters": adapters, "devices": devices, "drivers": drivers, "temp_files": temp_files}


def compare(before: dict, after: dict, ignore_temp_new: bool = True) -> list[str]:
    differences = []
    for section in ("adapters", "devices", "drivers"):
        old, new = before.get(section, {}), after.get(section, {})
        for key in sorted(set(old) | set(new)):
            if old.get(key) != new.get(key):
                differences.append(f"{section}: {key}: {old.get(key)} -> {new.get(key)}")
    old_files, new_files = before.get("temp_files", {}), after.get("temp_files", {})
    for path in sorted(set(old_files) - set(new_files)):
        differences.append(f"temp file missing: {path}")
    if not ignore_temp_new:   # other programs create temp files all the time
        for path in sorted(set(new_files) - set(old_files)):
            differences.append(f"temp file new: {path}")
    return differences


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "save":
        Path(argv[2]).write_text(json.dumps(capture(), indent=1), encoding="utf-8")
        print(f"Saved {argv[2]}")
        return 0
    if len(argv) == 4 and argv[1] == "compare":
        before = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        after = json.loads(Path(argv[3]).read_text(encoding="utf-8"))
        differences = compare(before, after)
        for line in differences:
            print(line)
        print("IDENTICAL" if not differences else f"{len(differences)} difference(s)")
        return 0 if not differences else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
