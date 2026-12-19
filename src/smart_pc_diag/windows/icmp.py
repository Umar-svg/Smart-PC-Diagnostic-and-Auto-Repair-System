"""ICMP echo ("ping") through the Windows IP Helper API (FR-SCN-011).

``IcmpSendEcho`` is used instead of running ``ping.exe`` because its result
is a status number, not text, so it works in every display language
(NFR-POR-003). It does not need administrator rights.
"""
from __future__ import annotations

import ipaddress
import sys
from typing import Protocol

from ..common.errors import WindowsApiError

_IP_SUCCESS = 0


class Pinger(Protocol):
    def ping(self, address: str, timeout_seconds: float) -> float | None:
        """Round-trip time in milliseconds, or None if there was no reply."""
        ...


class WindowsIcmpPinger:
    """Real implementation using iphlpapi.dll through ctypes (IPv4 only)."""

    def ping(self, address: str, timeout_seconds: float) -> float | None:
        if sys.platform != "win32":
            raise WindowsApiError("ICMP echo through IcmpSendEcho is only available on Windows.")
        try:
            ip = ipaddress.IPv4Address(address)
        except ValueError as exc:
            raise WindowsApiError(f"'{address}' is not an IPv4 address.") from exc

        import ctypes
        from ctypes import wintypes

        class IpOptionInformation(ctypes.Structure):
            _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte),
                        ("Flags", ctypes.c_ubyte), ("OptionsSize", ctypes.c_ubyte),
                        ("OptionsData", ctypes.c_void_p)]

        class IcmpEchoReply(ctypes.Structure):
            _fields_ = [("Address", wintypes.ULONG), ("Status", wintypes.ULONG),
                        ("RoundTripTime", wintypes.ULONG), ("DataSize", wintypes.USHORT),
                        ("Reserved", wintypes.USHORT), ("Data", ctypes.c_void_p),
                        ("Options", IpOptionInformation)]

        iphlpapi = ctypes.windll.iphlpapi  # type: ignore[attr-defined]
        iphlpapi.IcmpCreateFile.restype = wintypes.HANDLE
        iphlpapi.IcmpSendEcho.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.WORD,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        iphlpapi.IcmpSendEcho.restype = wintypes.DWORD
        iphlpapi.IcmpCloseHandle.argtypes = [wintypes.HANDLE]

        handle = iphlpapi.IcmpCreateFile()
        if not handle or handle == wintypes.HANDLE(-1).value:
            raise WindowsApiError("IcmpCreateFile failed.")
        try:
            payload = b"smart_pc_diag"
            reply_size = ctypes.sizeof(IcmpEchoReply) + len(payload) + 8
            reply = ctypes.create_string_buffer(reply_size)
            # IPAddr is the address in network byte order read as a native DWORD.
            destination = int.from_bytes(ip.packed, "little")
            count = iphlpapi.IcmpSendEcho(
                handle, destination, payload, len(payload), None, reply, reply_size,
                max(1, int(timeout_seconds * 1000)))
            if count == 0:
                return None
            echo = IcmpEchoReply.from_buffer(reply)
            return float(echo.RoundTripTime) if echo.Status == _IP_SUCCESS else None
        finally:
            iphlpapi.IcmpCloseHandle(handle)
