"""Driver fixes FIX-DRV-01 and FIX-DRV-02.

Both are "driver-related", so the invoker creates a Windows restore point
first and cancels the fix if that fails (FR-REM-008, BR-03):
``restore_point_required = True``.
"""
from __future__ import annotations

import ntpath

from ...common.models import Finding
from ...windows.device_control import DriverPackage, version_key
from ..base import (
    FixCommand, FixNotApplicableError, FixPreview, PlannedChange, Snapshot, VerifyResult,
)
from ..registry import register

SETTLE_SECONDS = 2


def resolve_device_id(command: FixCommand, finding: Finding) -> str:
    """Use the finding's device ID, or the single device of the named class (rule R-001)."""
    device_id = finding.details.get("device_id")
    if device_id:
        return str(device_id)
    device_class = finding.details.get("device_class")
    if device_class:
        devices = command.context.devices.devices_of_class(str(device_class))
        if len(devices) == 1:
            return devices[0].device_id
        if not devices:
            raise FixNotApplicableError(f"No {device_class} device was found.")
        raise FixNotApplicableError(
            f"There are {len(devices)} {device_class} devices; this fix will not guess which one. "
            "Roll back the right one in Device Manager.")
    raise FixNotApplicableError("The finding does not say which device to use.")


@register
class RestartDevice(FixCommand):
    """FIX-DRV-01: disable and re-enable a device. Undo returns it to its saved state."""

    fix_id = "FIX-DRV-01"
    restore_point_required = True

    def _state(self, finding: Finding):
        device_id = resolve_device_id(self, finding)
        state = self.context.devices.device_state(device_id)
        if not state.exists:
            raise FixNotApplicableError("The device is no longer present.")
        return state

    def preview(self, finding: Finding) -> FixPreview:
        state = self._state(finding)
        return FixPreview(
            [PlannedChange(f"Device '{state.name or state.device_id}'",
                           f"{'enabled' if state.enabled else 'disabled'}, problem code {state.error_code}",
                           "disabled for a moment, then enabled")],
            notes=["A Windows restore point is created first."],
            warnings=["The device stops working for a few seconds."])

    def snapshot(self, finding: Finding) -> Snapshot:
        state = self._state(finding)
        return {"device_id": state.device_id, "name": state.name, "enabled": state.enabled,
                "error_code": state.error_code}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        devices = self.context.devices
        devices.set_device_enabled(snapshot["device_id"], False)
        self.context.sleep(SETTLE_SECONDS)
        devices.set_device_enabled(snapshot["device_id"], True)
        self.context.sleep(SETTLE_SECONDS)

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        state = self.context.devices.device_state(snapshot["device_id"])
        ok = state.exists and state.error_code == 0
        return VerifyResult(ok, "the device works again (code 0)" if ok
                            else f"the device still reports problem code {state.error_code}")

    def undo(self, snapshot: Snapshot) -> None:
        self.context.devices.set_device_enabled(snapshot["device_id"], bool(snapshot["enabled"]))

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        state = self.context.devices.device_state(snapshot["device_id"])
        same = state.enabled == bool(snapshot["enabled"])
        return VerifyResult(same, "device state restored" if same else "device state differs")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        action = "Enable device" if snapshot.get("enabled") else "Disable device"
        return ["Press Win+X and open Device Manager.",
                f"Right-click '{snapshot.get('name') or snapshot.get('device_id')}' and choose {action}.",
                "If the PC misbehaves, use System Restore and pick the restore point made before this fix."]


@register
class RollBackDriver(FixCommand):
    """FIX-DRV-02: install the previous driver package from the driver store.

    Undo reinstalls the package that was active before. The restore point
    created first is the extra safety net (Table 12).
    """

    fix_id = "FIX-DRV-02"
    restore_point_required = True

    def _plan(self, finding: Finding) -> tuple[str, str, str, DriverPackage, DriverPackage]:
        devices = self.context.devices
        device_id = resolve_device_id(self, finding)
        installed = devices.installed_driver(device_id)
        if installed is None or not installed.hardware_id:
            raise FixNotApplicableError("Windows does not report an installed driver for this device.")
        packages = devices.driver_packages()
        current = next((p for p in packages
                        if p.published_name.lower() == installed.inf_name.lower()), None)
        if current is None:
            raise FixNotApplicableError(f"The current driver ({installed.inf_name}) is a built-in Windows "
                                        "driver; there is no earlier package to roll back to.")
        family = ntpath.basename(current.inf_path).lower()
        older = [p for p in packages if ntpath.basename(p.inf_path).lower() == family
                 and version_key(p.version) < version_key(installed.version)]
        if not older:
            raise FixNotApplicableError("No earlier version of this driver is stored on the PC, "
                                        "so it cannot be rolled back.")
        target = max(older, key=lambda p: version_key(p.version))
        return device_id, installed.hardware_id, installed.version, current, target

    def preview(self, finding: Finding) -> FixPreview:
        device_id, _hw, version, current, target = self._plan(finding)
        return FixPreview(
            [PlannedChange(f"Driver of {device_id}", f"version {version} ({current.published_name})",
                           f"version {target.version} ({target.published_name})")],
            notes=["A Windows restore point is created first."],
            warnings=["The screen may flicker or go dark for a few seconds while the driver changes.",
                      "Windows may ask for a restart afterwards."])

    def snapshot(self, finding: Finding) -> Snapshot:
        device_id, hardware_id, version, current, target = self._plan(finding)
        return {"device_id": device_id, "hardware_id": hardware_id,
                "current_version": version, "current_inf": current.inf_path,
                "target_version": target.version, "target_inf": target.inf_path}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        self.context.devices.install_driver(snapshot["hardware_id"], snapshot["target_inf"])

    def _version_now(self, snapshot: Snapshot) -> str:
        installed = self.context.devices.installed_driver(snapshot["device_id"])
        return installed.version if installed else ""

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        now = self._version_now(snapshot)
        expected = snapshot["target_version"]
        ok = version_key(now) == version_key(expected)
        return VerifyResult(ok, f"driver is now version {now}" if ok
                            else f"driver version is {now or 'unknown'}, expected {expected}")

    def undo(self, snapshot: Snapshot) -> None:
        self.context.devices.install_driver(snapshot["hardware_id"], snapshot["current_inf"])

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        now = self._version_now(snapshot)
        ok = version_key(now) == version_key(snapshot["current_version"])
        expected = snapshot["current_version"]
        return VerifyResult(ok, f"driver is back to version {now}" if ok
                            else f"driver version is {now or 'unknown'}, expected {expected}")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        return ["Press Win+X and open Device Manager; find the device and open Properties > Driver.",
                f"Choose Update driver > Browse my computer, and pick {snapshot.get('current_inf')}.",
                "Or open System Restore (rstrui.exe) and choose the restore point made before this fix."]
