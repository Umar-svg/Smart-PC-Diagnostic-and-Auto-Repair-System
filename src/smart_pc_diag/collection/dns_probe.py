"""Asking one specific DNS server to resolve a name (FR-SCN-012).

The normal resolver (``socket.gethostbyname``) asks whichever server Windows
prefers, so it cannot test each configured server separately. This module
builds a standard DNS query by hand (RFC 1035), sends it over UDP port 53 to
one server, and waits up to the timeout for that server's answer.

It is fully async (``asyncio`` datagram endpoint), so all servers on all
adapters are tested at the same time.
"""
from __future__ import annotations

import asyncio
import ipaddress
import secrets
import struct
import time
from dataclasses import dataclass

DNS_PORT = 53
_TYPE_A = 1
_CLASS_IN = 1
_FLAG_RECURSION_DESIRED = 0x0100
_FLAG_RESPONSE = 0x8000


@dataclass(frozen=True)
class DnsProbeResult:
    server: str
    answered: bool
    response_code: int | None = None   # 0 = NOERROR, 2 = SERVFAIL, 3 = NXDOMAIN
    answer_count: int = 0
    round_trip_ms: float | None = None
    error: str = ""

    @property
    def resolved(self) -> bool:
        return self.answered and self.response_code == 0 and self.answer_count > 0


def build_query(host: str, query_id: int) -> bytes:
    """Encode a recursive A-record query for ``host``."""
    labels = host.strip(".").split(".")
    if not host.strip(".") or any(not 0 < len(label) < 64 for label in labels):
        raise ValueError(f"'{host}' is not a valid host name.")
    header = struct.pack("!HHHHHH", query_id, _FLAG_RECURSION_DESIRED, 1, 0, 0, 0)
    name = b"".join(bytes([len(label)]) + label.encode("ascii") for label in labels) + b"\x00"
    return header + name + struct.pack("!HH", _TYPE_A, _CLASS_IN)


def parse_response(data: bytes, query_id: int) -> tuple[int, int]:
    """Return ``(response_code, answer_count)``; ValueError if it is not our answer."""
    if len(data) < 12:
        raise ValueError("response too short")
    reply_id, flags, _qd, answers, _ns, _ar = struct.unpack("!HHHHHH", data[:12])
    if reply_id != query_id:
        raise ValueError("response ID does not match the query")
    if not flags & _FLAG_RESPONSE:
        raise ValueError("packet is not a response")
    return flags & 0x000F, answers


class _OneShotProtocol(asyncio.DatagramProtocol):
    def __init__(self, query_id: int) -> None:
        self.query_id = query_id
        self.answer: asyncio.Future[tuple[int, int]] = asyncio.get_running_loop().create_future()

    def datagram_received(self, data: bytes, _addr: object) -> None:
        if self.answer.done():
            return
        try:
            self.answer.set_result(parse_response(data, self.query_id))
        except ValueError:
            pass  # ignore stray or spoofed packets; keep waiting

    def error_received(self, exc: Exception) -> None:
        if not self.answer.done():
            self.answer.set_exception(exc)


async def probe_dns_server(server: str, host: str, timeout_seconds: float,
                           port: int = DNS_PORT) -> DnsProbeResult:
    """Ask ``server`` to resolve ``host``. Never raises; problems go into the result."""
    try:
        ipaddress.ip_address(server)
    except ValueError:
        return DnsProbeResult(server, answered=False, error="not an IP address")

    query_id = secrets.randbelow(0x10000)
    try:
        packet = build_query(host, query_id)
    except ValueError as exc:
        return DnsProbeResult(server, answered=False, error=str(exc))

    loop = asyncio.get_running_loop()
    transport = None
    started = time.perf_counter()
    try:
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: _OneShotProtocol(query_id), remote_addr=(server, port))
        transport.sendto(packet)
        code, answers = await asyncio.wait_for(protocol.answer, timeout_seconds)
        elapsed = (time.perf_counter() - started) * 1000
        return DnsProbeResult(server, True, code, answers, elapsed)
    except asyncio.TimeoutError:
        return DnsProbeResult(server, answered=False, error=f"no answer within {timeout_seconds:g} s")
    except OSError as exc:
        return DnsProbeResult(server, answered=False, error=f"network error: {exc.strerror or exc}")
    finally:
        if transport is not None:
            transport.close()
