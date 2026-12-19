"""Network fixes FIX-NET-01 to FIX-NET-04 (SRS Table 12)."""
from __future__ import annotations

from ...common.models import Finding
from ..base import (
    FixCommand, FixNotApplicableError, FixPreview, PlannedChange, Snapshot, VerifyResult,
)
from ..registry import register

RECONNECT_WAIT_SECONDS = 20.0   # how long to wait for an adapter to come back up
POLL_SECONDS = 1.0


def _adapter_name(finding: Finding) -> str:
    name = finding.details.get("adapter") or finding.target
    if not name:
        raise FixNotApplicableError("The finding does not say which network adapter to use.")
    return str(name)


@register
class FlushDnsCache(FixCommand):
    """FIX-NET-01. Nothing to snapshot: the cache refills by itself (Table 12 footnote, VR-08)."""

    fix_id = "FIX-NET-01"

    def preview(self, finding: Finding) -> FixPreview:
        return FixPreview([PlannedChange("Windows DNS resolver cache", "cached name lookups",
                                         "empty (refills automatically as you browse)")])

    def snapshot(self, finding: Finding) -> Snapshot:
        return {}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        self.context.network.flush_dns_cache()

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        return VerifyResult(True, "ipconfig reported that the cache was flushed")

    def undo(self, snapshot: Snapshot) -> None:
        return None   # nothing to restore


@register
class ResetDnsToAutomatic(FixCommand):
    """FIX-NET-02: hand-set DNS servers -> automatic (DHCP). Undo puts the saved list back."""

    fix_id = "FIX-NET-02"

    def _current(self, finding: Finding) -> tuple[str, str, list[str]]:
        adapter = _adapter_name(finding)
        state = self.context.network.adapter_state(adapter)
        if not state.exists:
            raise FixNotApplicableError(f"Network adapter '{adapter}' no longer exists.")
        servers = self.context.network.static_dns_servers(state.guid)
        if not servers:
            raise FixNotApplicableError(f"'{adapter}' already gets its DNS servers automatically.")
        return adapter, state.guid, servers

    def preview(self, finding: Finding) -> FixPreview:
        adapter, _guid, servers = self._current(finding)
        return FixPreview([PlannedChange(f"DNS servers of '{adapter}'", ", ".join(servers),
                                         "automatic (from the router)")])

    def snapshot(self, finding: Finding) -> Snapshot:
        adapter, guid, servers = self._current(finding)
        return {"adapter": adapter, "guid": guid, "static_servers": servers}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        self.context.network.set_dns_automatic(snapshot["adapter"])

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        remaining = self.context.network.static_dns_servers(snapshot["guid"])
        return VerifyResult(not remaining, "DNS is now automatic" if not remaining
                            else f"hand-set servers still present: {', '.join(remaining)}")

    def undo(self, snapshot: Snapshot) -> None:
        self.context.network.set_dns_static(snapshot["adapter"], list(snapshot["static_servers"]))

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        now = self.context.network.static_dns_servers(snapshot["guid"])
        same = now == list(snapshot["static_servers"])
        return VerifyResult(same, "DNS servers restored" if same else f"DNS servers are now {now}")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        return [
            "Open Settings > Network & internet > Advanced network settings.",
            f"Select '{snapshot.get('adapter')}' > View additional properties > "
            "DNS server assignment > Edit.",
            f"Choose Manual, turn on IPv4 and enter: {', '.join(snapshot.get('static_servers', []))}.",
        ]


@register
class RestartNetworkAdapter(FixCommand):
    """FIX-NET-03: turn the adapter off and on. Undo returns it to its saved on/off state."""

    fix_id = "FIX-NET-03"

    def preview(self, finding: Finding) -> FixPreview:
        adapter = _adapter_name(finding)
        state = self.context.network.adapter_state(adapter)
        if not state.exists:
            raise FixNotApplicableError(f"Network adapter '{adapter}' no longer exists.")
        return FixPreview(
            [PlannedChange(f"Network adapter '{adapter}'", "enabled" if state.enabled else "disabled",
                           "disabled for a few seconds, then enabled")],
            warnings=["The network connection on this adapter drops for a few seconds."])

    def snapshot(self, finding: Finding) -> Snapshot:
        adapter = _adapter_name(finding)
        state = self.context.network.adapter_state(adapter)
        if not state.exists:
            raise FixNotApplicableError(f"Network adapter '{adapter}' no longer exists.")
        return {"adapter": adapter, "enabled": state.enabled,
                "gateway": finding.details.get("gateway")}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        network = self.context.network
        network.set_adapter_enabled(snapshot["adapter"], False)
        self.context.sleep(3)
        network.set_adapter_enabled(snapshot["adapter"], True)

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        network = self.context.network
        state = network.adapter_state(snapshot["adapter"])
        for _poll in range(int(RECONNECT_WAIT_SECONDS / POLL_SECONDS)):
            if state.connected:
                break
            self.context.sleep(POLL_SECONDS)
            state = network.adapter_state(snapshot["adapter"])
        if not state.enabled or not state.connected:
            return VerifyResult(False, "the adapter did not reconnect")
        gateway = snapshot.get("gateway")
        if gateway:
            settings = self.context.config.network
            if not network.gateway_reachable(gateway, settings.gateway_timeout_seconds,
                                             settings.gateway_ping_count):
                return VerifyResult(False, f"the router {gateway} still does not answer")
        return VerifyResult(True, "the adapter is connected" + (" and the router answers" if gateway else ""))

    def undo(self, snapshot: Snapshot) -> None:
        self.context.network.set_adapter_enabled(snapshot["adapter"], bool(snapshot["enabled"]))

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        state = self.context.network.adapter_state(snapshot["adapter"])
        same = state.enabled == bool(snapshot["enabled"])
        return VerifyResult(same, "adapter state restored" if same else "adapter state differs")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        action = "Enable" if snapshot.get("enabled") else "Disable"
        return ["Press Win+R, type ncpa.cpl and press Enter.",
                f"Right-click '{snapshot.get('adapter')}' and choose {action}."]


@register
class RenewDhcpLease(FixCommand):
    """FIX-NET-04: ask the router for a new address. Undo releases and renews again (Table 12)."""

    fix_id = "FIX-NET-04"

    def preview(self, finding: Finding) -> FixPreview:
        adapter = _adapter_name(finding)
        state = self.context.network.adapter_state(adapter)
        if not state.exists:
            raise FixNotApplicableError(f"Network adapter '{adapter}' no longer exists.")
        return FixPreview(
            [PlannedChange(f"IP address of '{adapter}'", ", ".join(state.ipv4_addresses) or "none",
                           "a new address from the router (DHCP)")],
            warnings=["The connection on this adapter may drop for a moment."])

    def snapshot(self, finding: Finding) -> Snapshot:
        adapter = _adapter_name(finding)
        state = self.context.network.adapter_state(adapter)
        return {"adapter": adapter, "ipv4": list(state.ipv4_addresses)}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        self.context.network.renew_dhcp(snapshot["adapter"])

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        state = self.context.network.adapter_state(snapshot["adapter"])
        if state.ipv4_addresses and not state.has_apipa:
            return VerifyResult(True, f"new address {', '.join(state.ipv4_addresses)}")
        return VerifyResult(False, "the router still did not give out an address")

    def undo(self, snapshot: Snapshot) -> None:
        self.context.network.release_dhcp(snapshot["adapter"])
        self.context.network.renew_dhcp(snapshot["adapter"])

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        name = snapshot.get("adapter")
        return ["Open a terminal and run:", f'  ipconfig /release "{name}"', f'  ipconfig /renew "{name}"']
