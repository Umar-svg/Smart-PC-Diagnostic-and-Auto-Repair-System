"""Network collector (FR-SCN-010, 011, 012, NFR-REL-004, NFR-SEC-001).

The only traffic it creates is ICMP echo to each connected adapter's default
gateway and one DNS query to each configured DNS server. All of these checks
run at the same time; each has its own timeout (2 s per ping, 3 s per DNS
server), so a dead server cannot slow the scan down.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable

from ..common.errors import WindowsApiError
from ..common.models import Category
from ..config import NetworkSettings
from ..windows.icmp import Pinger
from ..windows.registry import RegistryReader
from ..windows.wmi_client import WmiClient, as_int, as_list
from .base import in_thread
from .dns_probe import DnsProbeResult, probe_dns_server
from .models import AdapterInfo, CollectionResult, DnsCheck, GatewayCheck, NetworkData

log = logging.getLogger(__name__)

CONFIG_QUERY = ("SELECT Description, InterfaceIndex, SettingID, IPAddress, IPSubnet, "
                "DefaultIPGateway, DNSServerSearchOrder, DHCPEnabled "
                "FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled = TRUE")
ADAPTER_QUERY = ("SELECT InterfaceIndex, NetConnectionID, NetConnectionStatus "
                 "FROM Win32_NetworkAdapter WHERE NetConnectionID IS NOT NULL")
_CONNECTED = 2  # Win32_NetworkAdapter.NetConnectionStatus "Connected"

DnsProbe = Callable[[str, str, float], Awaitable[DnsProbeResult]]


def _is_ipv4(text: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(text), ipaddress.IPv4Address)
    except ValueError:
        return False


class NetworkCollector:
    category = Category.NETWORK

    def __init__(self, wmi: WmiClient, registry: RegistryReader, pinger: Pinger,
                 settings: NetworkSettings, dns_probe: DnsProbe = probe_dns_server) -> None:
        self._wmi = wmi
        self._registry = registry
        self._pinger = pinger
        self._settings = settings
        self._dns_probe = dns_probe

    async def collect(self) -> CollectionResult:
        result = CollectionResult(Category.NETWORK)
        data = NetworkData(test_host=self._settings.dns_test_host)
        result.data = data
        try:
            data.adapters = await self._adapters()
        except WindowsApiError as exc:
            result.add_problem(f"adapter settings could not be read: {exc}")
            data.adapters_read = False
            return result

        connected = [a for a in data.adapters if a.connected]
        gateway_jobs = [self._check_gateway(a.name, g) for a in connected
                        for g in a.gateways if _is_ipv4(g)]
        dns_jobs = [self._check_dns(a.name, s) for a in connected for s in a.dns_servers]
        checks = await asyncio.gather(*gateway_jobs, *dns_jobs)
        data.gateway_checks = list(checks[:len(gateway_jobs)])
        data.dns_checks = list(checks[len(gateway_jobs):])
        for check in data.gateway_checks:
            if check.error:
                result.add_problem(f"gateway test for {check.adapter} could not run: {check.error}")
        return result

    async def _adapters(self) -> list[AdapterInfo]:
        configs = await in_thread(self._wmi.query, CONFIG_QUERY)
        names = {as_int(r.get("InterfaceIndex")): r for r in await in_thread(self._wmi.query, ADAPTER_QUERY)}
        adapters = []
        for row in configs:
            index = as_int(row.get("InterfaceIndex"), -1)
            named = names.get(index, {})
            addresses = [str(a) for a in as_list(row.get("IPAddress"))]
            subnets = [str(s) for s in as_list(row.get("IPSubnet"))]
            ipv4 = [(a, subnets[i] if i < len(subnets) else "")
                    for i, a in enumerate(addresses) if _is_ipv4(a)]
            guid = str(row.get("SettingID") or "")
            adapters.append(AdapterInfo(
                name=str(named.get("NetConnectionID") or row.get("Description") or f"Interface {index}"),
                description=str(row.get("Description") or ""),
                guid=guid,
                interface_index=index if index is not None else -1,
                connected=as_int(named.get("NetConnectionStatus")) == _CONNECTED,
                dhcp_enabled=bool(row.get("DHCPEnabled")),
                ipv4_addresses=tuple(a for a, _ in ipv4),
                subnets=tuple(s for _, s in ipv4),
                gateways=tuple(str(g) for g in as_list(row.get("DefaultIPGateway"))),
                dns_servers=tuple(str(s) for s in as_list(row.get("DNSServerSearchOrder"))),
                static_dns_servers=await self._static_dns(guid),
            ))
        return sorted(adapters, key=lambda a: (not a.connected, a.name.lower()))

    async def _static_dns(self, guid: str) -> tuple[str, ...] | None:
        if not guid:
            return None
        try:
            return tuple(await in_thread(self._registry.static_dns_servers, guid))
        except WindowsApiError as exc:
            log.warning("Static DNS settings unreadable for %s: %s", guid, exc)
            return None

    async def _check_gateway(self, adapter: str, gateway: str) -> GatewayCheck:
        """Up to N echo requests, each with the timeout; reachable on the first reply (FR-SCN-011)."""
        for _attempt in range(self._settings.gateway_ping_count):
            try:
                rtt = await in_thread(self._pinger.ping, gateway, self._settings.gateway_timeout_seconds)
            except WindowsApiError as exc:
                return GatewayCheck(adapter, gateway, False, None, str(exc))
            if rtt is not None:
                return GatewayCheck(adapter, gateway, True, rtt)
        return GatewayCheck(adapter, gateway, False, None)

    async def _check_dns(self, adapter: str, server: str) -> DnsCheck:
        probe = await self._dns_probe(server, self._settings.dns_test_host,
                                      self._settings.dns_timeout_seconds)
        return DnsCheck(adapter, server, probe.answered, probe.resolved, probe.response_code,
                        probe.round_trip_ms, probe.error)
