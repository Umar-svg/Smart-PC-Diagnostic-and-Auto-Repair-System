"""The fix catalogue from SRS Table 12.

This is only the *list* of fixes (ID, description, class, undo action, whether
administrator rights are needed). The diagnosis layer uses it to check that a
rule names a real fix (VR-07). The command classes that actually perform each
fix live in the remediation layer (Phase 4); a test checks that every entry
here has one.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import FixClass


@dataclass(frozen=True)
class FixInfo:
    fix_id: str
    title: str
    fix_class: FixClass
    undo_action: str
    needs_admin: bool
    # Not in the SRS: a plain guide for the person deciding, shown in the GUI.
    # Low = nothing the user would notice; Medium = a short interruption or lost
    # unsaved work; High = a driver change that may need a restart.
    risk: str = "Medium"
    risk_reason: str = ""


FIX_CATALOGUE: dict[str, FixInfo] = {info.fix_id: info for info in (
    FixInfo("FIX-NET-01", "Flush the DNS resolver cache", FixClass.REVERSIBLE,
            "Nothing to restore; the cache refills on its own", False,
            risk="Low",
            risk_reason="Only clears remembered name lookups; nothing else changes."),
    FixInfo("FIX-NET-02", "Reset the adapter's DNS servers to automatic (DHCP)", FixClass.REVERSIBLE,
            "Restore the saved static DNS server list", True,
            risk="Medium",
            risk_reason="Changes DNS settings; the saved list can be put back."),
    FixInfo("FIX-NET-03", "Disable and re-enable the network adapter", FixClass.REVERSIBLE,
            "Return the adapter to its saved enabled state", True,
            risk="Medium",
            risk_reason="The connection on this adapter drops for a few seconds."),
    FixInfo("FIX-NET-04", "Renew the DHCP lease on the adapter", FixClass.REVERSIBLE,
            "Release and renew again; the earlier lease is recorded", True,
            risk="Medium",
            risk_reason="The connection may drop for a moment while a new address is requested."),
    FixInfo("FIX-PRC-01", "End the not-responding program", FixClass.BEST_EFFORT,
            "Start the program again from its saved path and arguments", False,
            risk="Medium",
            risk_reason="Unsaved work in the program is lost; it can be restarted, not restored."),
    FixInfo("FIX-DSK-01", "Move temporary files into quarantine", FixClass.REVERSIBLE,
            "Move the files back to their original folders", False,
            risk="Low",
            risk_reason="Only old temporary files are moved, and they can be moved back."),
    FixInfo("FIX-DRV-01", "Disable and re-enable the device", FixClass.REVERSIBLE,
            "Return the device to its saved enabled state", True,
            risk="Medium",
            risk_reason="The device stops for a few seconds; a restore point is made first."),
    FixInfo("FIX-DRV-02", "Roll the device back to its previous driver", FixClass.REVERSIBLE,
            "Reinstall the saved driver package; restore point as backup", True,
            risk="High",
            risk_reason="Changes the installed driver and may need a restart; a restore point comes first."),
)}


def fix_info(fix_id: str) -> FixInfo | None:
    return FIX_CATALOGUE.get(fix_id)
