"""The async DNS probe, tested against a tiny fake DNS server on 127.0.0.1."""
import asyncio
import struct

import pytest

from smart_pc_diag.collection.dns_probe import build_query, parse_response, probe_dns_server


class FakeDnsServer(asyncio.DatagramProtocol):
    """Replies according to ``mode``: ok, nxdomain, silent, wrong-id-then-ok."""

    def __init__(self, mode: str) -> None:
        self.mode = mode

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        query_id = struct.unpack("!H", data[:2])[0]
        if self.mode == "silent":
            return
        if self.mode == "wrong-id-then-ok":
            self.transport.sendto(struct.pack("!HHHHHH", query_id ^ 1, 0x8180, 1, 1, 0, 0), addr)
        rcode, answers = (3, 0) if self.mode == "nxdomain" else (0, 1)
        self.transport.sendto(struct.pack("!HHHHHH", query_id, 0x8180 | rcode, 1, answers, 0, 0)
                              + data[12:], addr)


async def _probe_with_server(mode: str, timeout: float = 1.0):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(lambda: FakeDnsServer(mode),
                                                       local_addr=("127.0.0.1", 0))
    port = transport.get_extra_info("sockname")[1]
    try:
        return await probe_dns_server("127.0.0.1", "www.microsoft.com", timeout, port=port)
    finally:
        transport.close()


def test_server_that_resolves():
    result = asyncio.run(_probe_with_server("ok"))
    assert result.answered and result.resolved and result.round_trip_ms is not None


def test_server_that_answers_nxdomain():
    result = asyncio.run(_probe_with_server("nxdomain"))
    assert result.answered and not result.resolved and result.response_code == 3


def test_silent_server_times_out():
    result = asyncio.run(_probe_with_server("silent", timeout=0.2))
    assert not result.answered and "0.2 s" in result.error


def test_mismatched_reply_is_ignored():
    assert asyncio.run(_probe_with_server("wrong-id-then-ok")).resolved


def test_bad_inputs_never_raise():
    assert asyncio.run(probe_dns_server("not-an-ip", "x.com", 1)).error == "not an IP address"
    assert not asyncio.run(probe_dns_server("127.0.0.1", "bad..name", 1)).answered


def test_query_encoding():
    packet = build_query("www.microsoft.com", 0x1234)
    assert packet[:2] == b"\x12\x34" and b"\x09microsoft\x03com\x00" in packet
    with pytest.raises(ValueError):
        build_query("", 1)


@pytest.mark.parametrize("data", [b"short", struct.pack("!HHHHHH", 1, 0x0100, 1, 0, 0, 0)])
def test_parse_rejects_non_answers(data):
    with pytest.raises(ValueError):
        parse_response(data, 1)
