"""Reading and changing network adapter settings for FIX-NET-01 to 04.

Changes use Windows' own tools: ``ipconfig`` for the DNS cache and DHCP
lease, and the built-in PowerShell NetAdapter/DnsClient cmdlets for DNS
servers and enabling adapters. State is read back through WMI and the
registry, so every fix can check its own result.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Protocol

from ..common.errors import WindowsApiError
from .commands import run_powershell, run_tool
from .icmp import Pinger
from .powershell import quote
from .registry import RegistryReader
from .wmi_client import WmiClient, as_int, as_list, escape_wql_string


@dataclass(frozen=True)
class AdapterState:
    name: str
    exists: bool
    enabled: bool
    connected: bool
    guid: str = ""
    ipv4_addresses: tuple[str, ...] = ()
    gateways: tuple[str, ...] = ()

    @property
    def has_apipa(self) -> bool:
        return any(a.startswith("169.254.") for a in self.ipv4_addresses)


class NetworkControl(Protocol):
    def adapter_state(self, adapter: str) -> AdapterState: ...
    def static_dns_servers(self, guid: str) -> list[str]: ...
    def flush_dns_cache(self) -> None: ...
    def set_dns_automatic(self, adapter: str) -> None: ...
    def set_dns_static(self, adapter: str, servers: list[str]) -> None: ...
    def set_adapter_enabled(self, adapter: str, enabled: bool) -> None: ...
    def release_dhcp(self, adapter: str) -> None: ...
    def renew_dhcp(self, adapter: str) -> None: ...
    def gateway_reachable(self, gateway: str, timeout_seconds: float, attempts: int) -> bool: ...


def check_adapter_name(name: str) -> str:
    """Adapter names come from Windows, but check them anyway before passing them on."""
    if not name or len(name) > 256 or any(ch in name for ch in "\r\n\0\"'"):
        raise WindowsApiError(f"Refusing to use the adapter name {name!r}.")
    return name


def check_ip_list(servers: list[str]) -> list[str]:
    for server in servers:
        ipaddress.ip_address(server)   # ValueError for anything that is not an address
    return servers


class WindowsNetworkControl:
    def __init__(self, wmi: WmiClient, registry: RegistryReader, pinger: Pinger,
                 timeout_seconds: float = 60.0) -> None:
        self._wmi = wmi
        self._registry = registry
        self._pinger = pinger
        self._timeout = timeout_seconds

    def adapter_state(self, adapter: str) -> AdapterState:
        name = escape_wql_string(check_adapter_name(adapter))
        rows = self._wmi.query("SELECT InterfaceIndex, NetEnabled, NetConnectionStatus, GUID "
                               f"FROM Win32_NetworkAdapter WHERE NetConnectionID = '{name}'")
        if not rows:
            return AdapterState(adapter, exists=False, enabled=False, connected=False)
        row = rows[0]
        index = as_int(row.get("InterfaceIndex"), -1)
        configs = self._wmi.query("SELECT IPAddress, DefaultIPGateway, SettingID "
                                  "FROM Win32_NetworkAdapterConfiguration "
                                  f"WHERE InterfaceIndex = {int(index)}")
        config = configs[0] if configs else {}
        return AdapterState(
            name=adapter, exists=True, enabled=bool(row.get("NetEnabled")),
            connected=as_int(row.get("NetConnectionStatus")) == 2,
            guid=str(config.get("SettingID") or row.get("GUID") or ""),
            ipv4_addresses=tuple(str(a) for a in as_list(config.get("IPAddress")) if ":" not in str(a)),
            gateways=tuple(str(g) for g in as_list(config.get("DefaultIPGateway"))),
        )

    def static_dns_servers(self, guid: str) -> list[str]:
        return self._registry.static_dns_servers(guid)

    def flush_dns_cache(self) -> None:
        run_tool("ipconfig", ["/flushdns"], self._timeout)

    def set_dns_automatic(self, adapter: str) -> None:
        run_powershell(f"Set-DnsClientServerAddress -InterfaceAlias {quote(check_adapter_name(adapter))} "
                       "-ResetServerAddresses", self._timeout)

    def set_dns_static(self, adapter: str, servers: list[str]) -> None:
        if not servers:
            raise WindowsApiError("At least one DNS server is needed.")
        addresses = ",".join(quote(s) for s in check_ip_list(servers))
        run_powershell(f"Set-DnsClientServerAddress -InterfaceAlias {quote(check_adapter_name(adapter))} "
                       f"-ServerAddresses {addresses}", self._timeout)

    def set_adapter_enabled(self, adapter: str, enabled: bool) -> None:
        verb = "Enable-NetAdapter" if enabled else "Disable-NetAdapter"
        run_powershell(f"{verb} -Name {quote(check_adapter_name(adapter))} -Confirm:$false",
                       self._timeout)

    def release_dhcp(self, adapter: str) -> None:
        run_tool("ipconfig", ["/release", check_adapter_name(adapter)], self._timeout)

    def renew_dhcp(self, adapter: str) -> None:
        run_tool("ipconfig", ["/renew", check_adapter_name(adapter)], self._timeout)

    def gateway_reachable(self, gateway: str, timeout_seconds: float, attempts: int) -> bool:
        return any(self._pinger.ping(gateway, timeout_seconds) is not None for _ in range(attempts))
