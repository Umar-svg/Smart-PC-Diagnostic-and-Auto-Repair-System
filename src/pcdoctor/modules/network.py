"""Network module: finds a broken DNS setup and repairs it reversibly.

Windows only. Needs an elevated (administrator) shell to apply the fix.
"""
from __future__ import annotations

import platform
import socket
import subprocess
import time
from typing import Any

from ..core.fix import Finding, Fix, Reversibility, Severity

PUBLIC_DNS = ["1.1.1.1", "8.8.8.8"]
TEST_HOST = "example.com"


def _is_windows() -> bool:
    return platform.system() == "Windows"


def _q(value: str) -> str:
    """Quote a value for a PowerShell single-quoted string."""
    return "'" + value.replace("'", "''") + "'"


def _ps(command: str) -> str:
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return result.stdout.strip()


def _active_interface() -> str:
    return _ps(
        "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | "
        "Sort-Object RouteMetric | Select-Object -First 1).InterfaceAlias"
    )


def _dns_works() -> bool:
    try:
        socket.gethostbyname(TEST_HOST)
        return True
    except OSError:
        return False


def _ip_reachable() -> bool:
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=3):
            return True
    except OSError:
        return False


def scan() -> list[Finding]:
    if not _is_windows() or _dns_works():
        return []
    if not _ip_reachable():
        return [Finding(
            id="net.offline", module="network",
            title="No network connectivity",
            detail="Neither DNS lookups nor a direct IP connection work. "
                   "Check the cable, Wi-Fi, or router. There is nothing safe to auto-fix here.",
            severity=Severity.CRITICAL,
        )]
    return [Finding(
        id="net.dns.unresolved", module="network",
        title="DNS lookups are failing",
        detail="The internet is reachable by IP address but names do not resolve.",
        severity=Severity.WARNING, fix_id="net.dns.set_public",
        data={"interface": _active_interface()},
    )]


class SetPublicDnsFix(Fix):
    fix_id = "net.dns.set_public"
    description = "Point the active adapter at Cloudflare and Google DNS"
    reversibility = Reversibility.FULL

    def snapshot(self, finding: Finding) -> dict[str, Any]:
        alias = finding.data["interface"]
        # NameServer in the registry holds only *manually set* servers. Empty
        # means the adapter was on automatic (DHCP) DNS, so undo can reset it.
        raw = _ps(
            f"$g=(Get-NetAdapter -InterfaceAlias {_q(alias)}).InterfaceGuid; "
            '(Get-ItemProperty "HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip'
            '\\Parameters\\Interfaces\\$g").NameServer'
        )
        static = [s for s in raw.replace(",", " ").split() if s]
        return {"interface": alias, "static_servers": static}

    def apply(self, finding: Finding, snapshot: dict[str, Any]) -> None:
        servers = ",".join(_q(s) for s in PUBLIC_DNS)
        _ps(f"Set-DnsClientServerAddress -InterfaceAlias {_q(snapshot['interface'])} "
            f"-ServerAddresses {servers}; Clear-DnsClientCache")

    def verify(self, finding: Finding) -> bool:
        for _ in range(3):
            if _dns_works():
                return True
            time.sleep(1)
        return False

    def undo(self, finding: Finding, snapshot: dict[str, Any]) -> None:
        alias = _q(snapshot["interface"])
        if snapshot["static_servers"]:
            servers = ",".join(_q(s) for s in snapshot["static_servers"])
            _ps(f"Set-DnsClientServerAddress -InterfaceAlias {alias} -ServerAddresses {servers}")
        else:
            _ps(f"Set-DnsClientServerAddress -InterfaceAlias {alias} -ResetServerAddresses")
        _ps("Clear-DnsClientCache")


FIXES: list[Fix] = [SetPublicDnsFix()]
