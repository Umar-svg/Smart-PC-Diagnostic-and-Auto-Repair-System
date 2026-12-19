"""Read-only registry lookups.

Windows keeps manually set DNS servers in the ``NameServer`` value of each
adapter's TCP/IP key. An empty value means the adapter takes its DNS servers
from DHCP. Phase 4's FIX-NET-02 needs this to know whether there is a static
list to save and later restore.
"""
from __future__ import annotations

import re
import sys
from typing import Protocol

from ..common.errors import WindowsApiError

_GUID = re.compile(r"^\{[0-9A-Fa-f-]{36}\}$")
_INTERFACES_KEY = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"


class RegistryReader(Protocol):
    def static_dns_servers(self, adapter_guid: str) -> list[str]:
        """Manually configured IPv4 DNS servers; empty list when DHCP provides them."""
        ...


def split_name_servers(raw: str) -> list[str]:
    """``NameServer`` may be separated by commas or spaces."""
    return [part for part in re.split(r"[,\s]+", raw.strip()) if part]


class WinRegRegistryReader:
    def static_dns_servers(self, adapter_guid: str) -> list[str]:
        if sys.platform != "win32":
            raise WindowsApiError("The registry is only available on Windows.")
        if not _GUID.match(adapter_guid):
            raise WindowsApiError(f"'{adapter_guid}' is not an adapter GUID.")
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                f"{_INTERFACES_KEY}\\{adapter_guid}", 0, winreg.KEY_READ) as key:
                value, _type = winreg.QueryValueEx(key, "NameServer")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise WindowsApiError(f"Cannot read DNS settings for {adapter_guid}: {exc}") from exc
        return split_name_servers(str(value or ""))
