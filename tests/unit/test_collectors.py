"""Disk, driver, process and network collectors, run against fakes."""
import asyncio

import pytest

from smart_pc_diag.collection import disk as disk_module
from smart_pc_diag.collection.disk import DiskCollector, folder_size_bytes, temp_bytes_by_drive
from smart_pc_diag.collection.dns_probe import DnsProbeResult
from smart_pc_diag.collection.drivers import DriverCollector
from smart_pc_diag.collection.network import NetworkCollector
from smart_pc_diag.collection.processes import ProcessCollector, cpu_percent_of_total
from smart_pc_diag.common.errors import AccessDeniedError, WindowsApiError
from smart_pc_diag.config import load_config
from smart_pc_diag.knowledge.error_codes import load_catalog
from tests.unit.fakes import (
    FakeEvents, FakeHung, FakePinger, FakeProcessSource, FakeRegistry, FakeWmi, details, event, proc,
)

CONFIG = load_config()
GB = 1024 ** 3


def run(coro):
    return asyncio.run(coro)


# -- disk ----------------------------------------------------------------------

def _disk(wmi, events=None, temp=None, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr(disk_module, "temp_bytes_by_drive", lambda _f: temp or {})
    return DiskCollector(wmi, events or FakeEvents(), CONFIG.disk, ["%TEMP%"])


def test_disk_volumes_temp_smart_and_events(monkeypatch):
    wmi = FakeWmi({
        "Win32_LogicalDisk": [
            {"DeviceID": "C:", "VolumeName": "OS", "Size": str(200 * GB), "FreeSpace": str(8 * GB)},
            {"DeviceID": "E:", "VolumeName": None, "Size": None, "FreeSpace": None},  # empty reader
        ],
        "FailurePredictStatus": [{"InstanceName": "SCSI\\DISK&VEN_X\\1_0", "PredictFailure": True,
                                  "Reason": 5}],
        "Win32_DiskDrive": [{"PNPDeviceID": "SCSI\\DISK&VEN_X\\1", "Model": "Samsung SSD"}],
    })
    events = FakeEvents({"Ntfs": [event("Ntfs", 55)], "disk": [event("disk", 7, "2026-12-01T00:00:00+00:00")]})
    result = run(_disk(wmi, events, {"C:": 3 * GB}, monkeypatch).collect())

    assert result.complete
    [volume] = result.data.volumes
    assert volume.drive == "C:" and volume.free_percent == pytest.approx(4.0)
    assert volume.reclaimable_temp_bytes == 3 * GB
    assert result.data.health[0].model == "Samsung SSD" and result.data.health[0].predict_failure
    assert [e.provider for e in result.data.events] == ["disk", "Ntfs"]   # oldest first
    assert ("root\\wmi" in ns for _q, ns in wmi.queries)
    assert all(c[3] == [1, 2] for c in events.calls)                       # critical + error only


def test_disk_smart_access_denied_marks_incomplete(monkeypatch):
    wmi = FakeWmi({"Win32_LogicalDisk": [], "FailurePredictStatus": AccessDeniedError("denied")})
    result = run(_disk(wmi, monkeypatch=monkeypatch).collect())
    assert not result.complete and "administrator" in result.reason
    assert result.data.health is None


def test_disk_without_smart_support_is_not_an_error(monkeypatch):
    wmi = FakeWmi({"FailurePredictStatus": WindowsApiError("not supported")})
    result = run(_disk(wmi, monkeypatch=monkeypatch).collect())
    assert result.complete and result.data.health == []


def test_disk_wmi_failure_is_incomplete_but_returns(monkeypatch):
    wmi = FakeWmi({"Win32_LogicalDisk": WindowsApiError("WMI broken")})
    result = run(_disk(wmi, monkeypatch=monkeypatch).collect())
    assert not result.complete and "volume sizes" in result.reason


def test_temp_folder_sizes(tmp_path, monkeypatch):
    (tmp_path / "a.tmp").write_bytes(b"x" * 100)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.tmp").write_bytes(b"y" * 50)
    assert folder_size_bytes(str(tmp_path)) == 150
    assert folder_size_bytes(str(tmp_path), max_files=1) in (50, 100)
    monkeypatch.setenv("SPD_TEST_TEMP", str(tmp_path))
    assert sum(temp_bytes_by_drive(["%SPD_TEST_TEMP%", "%SPD_MISSING_VAR%"]).values()) == 150


# -- drivers -------------------------------------------------------------------

def test_driver_problem_devices_with_meaning_and_version():
    wmi = FakeWmi({
        "Win32_PnPEntity": [{"Name": "Wireless Adapter", "PNPDeviceID": "PCI\\VEN_1&DEV_2\\3",
                             "PNPClass": "Net", "ConfigManagerErrorCode": 43}],
        "Win32_PnPSignedDriver": [{"DeviceID": "pci\\ven_1&dev_2\\3", "DriverVersion": "22.1.0.4"}],
    })
    events = FakeEvents({"Display": [event("Display", 4101)]})
    collector = DriverCollector(wmi, events, load_catalog(), 7)
    result = run(collector.collect())
    [device] = result.data.devices
    assert device.error_code == 43 and "reported a problem" in device.error_meaning
    assert device.driver_version == "22.1.0.4"
    assert [e.event_id for e in result.data.events] == [4101]
    assert ("System", "Display", 7, None, [4101]) in events.calls


def test_driver_version_query_skipped_when_no_problem_devices():
    wmi = FakeWmi({})
    run(DriverCollector(wmi, FakeEvents(), load_catalog(), 7).collect())
    assert not any("PnPSignedDriver" in q for q, _ in wmi.queries)


def test_driver_event_failure_is_reported():
    events = FakeEvents({"Display": WindowsApiError("log unavailable")})
    result = run(DriverCollector(FakeWmi({}), events, load_catalog(), 7).collect())
    assert not result.complete and "Display" in result.reason


# -- processes -----------------------------------------------------------------

def test_cpu_percent_is_share_of_total_cpu():
    assert cpu_percent_of_total(proc(1, "a", 0), proc(1, "a", 40), 10, 4) == pytest.approx(100)
    assert cpu_percent_of_total(proc(1, "a", 0), proc(1, "a", 10), 10, 4) == pytest.approx(25)
    assert cpu_percent_of_total(proc(1, "a", 5), proc(1, "a", 1), 10, 4) == 0.0   # PID reuse
    assert cpu_percent_of_total(proc(1, "a", 0), proc(1, "a", 1), 0, 4) == 0.0


def _process_collector(first, second, hung=None, events=None, **source_kw):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    ticks = iter([100.0, 110.0])
    source = FakeProcessSource(first, second, **source_kw)
    collector = ProcessCollector(source, hung or FakeHung(), events or FakeEvents(),
                                 CONFIG.processes, sleep=fake_sleep, clock=lambda: next(ticks))
    return collector, slept


def test_process_thresholds_hung_and_crashes():
    first = [proc(10, "miner.exe", 0), proc(11, "chrome.exe", 0, rss=6 * GB),
             proc(12, "idle.exe", 0), proc(13, "frozen.exe", 0)]
    second = [proc(10, "miner.exe", 34.0), proc(11, "chrome.exe", 1, rss=6 * GB),
              proc(12, "idle.exe", 1), proc(13, "frozen.exe", 0), proc(99, "new.exe", 50)]
    crashes = FakeEvents({"Application Error": [event("Application Error", 1000, log="Application")]})
    collector, slept = _process_collector(first, second, FakeHung({13}), crashes,
                                          details={13: details("C:\\apps\\frozen.exe")})
    result = run(collector.collect())

    data = result.data
    assert slept == [10] and data.sampling_seconds == 10
    assert [p.name for p in data.heavy] == ["miner.exe", "chrome.exe"]   # 85% CPU, 37.5% memory
    assert data.heavy[0].cpu_percent == pytest.approx(85)
    assert [p.pid for p in data.hung] == [13] and data.hung[0].exe == "C:\\apps\\frozen.exe"
    assert len(data.crashes) == 1 and result.complete


def test_process_exactly_at_threshold_is_not_flagged():
    collector, _ = _process_collector([proc(1, "a", 0)], [proc(1, "a", 32.0)])  # exactly 80%
    assert run(collector.collect()).data.heavy == []


def test_hung_check_failure_marks_incomplete():
    collector, _ = _process_collector([], [], FakeHung(error=WindowsApiError("no desktop")))
    result = run(collector.collect())
    assert not result.complete and "not-responding" in result.reason


# -- network -------------------------------------------------------------------

ETH_GUID = "{11111111-2222-3333-4444-555555555555}"


def _network_wmi(ip="192.168.1.20", gateway="192.168.1.1", dns=("192.168.1.1", "8.8.8.8"),
                 status=2):
    return FakeWmi({
        "Win32_NetworkAdapterConfiguration": [{
            "Description": "Intel Ethernet", "InterfaceIndex": 7, "SettingID": ETH_GUID,
            "IPAddress": (ip, "fe80::1"), "IPSubnet": ("255.255.255.0", "64"),
            "DefaultIPGateway": (gateway,) if gateway else None,
            "DNSServerSearchOrder": dns, "DHCPEnabled": True}],
        "Win32_NetworkAdapter": [{"InterfaceIndex": 7, "NetConnectionID": "Ethernet0",
                                  "NetConnectionStatus": status}],
    })


def _fake_probe(answers):
    async def probe(server, host, timeout):
        return answers.get(server, DnsProbeResult(server, False, error="no answer within 3 s"))
    return probe


def test_network_adapter_gateway_and_dns_checks():
    probe = _fake_probe({"192.168.1.1": DnsProbeResult("192.168.1.1", True, 0, 1, 12.0)})
    pinger = FakePinger({"192.168.1.1": [None, 3.0]})    # first echo lost, second answered
    collector = NetworkCollector(_network_wmi(), FakeRegistry({ETH_GUID: ["8.8.8.8"]}), pinger,
                                 CONFIG.network, dns_probe=probe)
    result = run(collector.collect())
    data = result.data

    [adapter] = data.adapters
    assert adapter.name == "Ethernet0" and adapter.connected and not adapter.has_apipa
    assert adapter.ipv4_addresses == ("192.168.1.20",) and adapter.subnets == ("255.255.255.0",)
    assert adapter.static_dns_servers == ("8.8.8.8",)
    assert data.gateway_checks[0].reachable and data.gateway_checks[0].round_trip_ms == 3.0
    assert [(d.server, d.resolved) for d in data.dns_checks] == [("192.168.1.1", True), ("8.8.8.8", False)]
    assert not data.offline and result.complete


def test_network_apipa_and_dead_gateway():
    collector = NetworkCollector(_network_wmi(ip="169.254.10.5", dns=()), FakeRegistry(),
                                 FakePinger({}), CONFIG.network, dns_probe=_fake_probe({}))
    data = run(collector.collect()).data
    assert data.adapters[0].has_apipa
    assert not data.gateway_checks[0].reachable


def test_network_offline_is_reported_not_failed():
    pinger = FakePinger({})
    collector = NetworkCollector(_network_wmi(gateway=None, status=7), FakeRegistry(), pinger,
                                 CONFIG.network, dns_probe=_fake_probe({}))
    result = run(collector.collect())
    assert result.data.offline and result.complete
    assert pinger.calls == [] and result.data.dns_checks == []   # disconnected: nothing sent


def test_network_ping_unavailable_marks_incomplete():
    collector = NetworkCollector(_network_wmi(dns=()), FakeRegistry(fail=True),
                                 FakePinger(WindowsApiError("iphlpapi missing")), CONFIG.network,
                                 dns_probe=_fake_probe({}))
    result = run(collector.collect())
    assert not result.complete and "gateway test" in result.reason
    assert result.data.adapters[0].static_dns_servers is None


def test_network_wmi_failure():
    wmi = FakeWmi({"Win32_NetworkAdapterConfiguration": WindowsApiError("WMI broken")})
    result = run(NetworkCollector(wmi, FakeRegistry(), FakePinger({}), CONFIG.network).collect())
    assert not result.complete and result.data.adapters == []
    assert not result.data.offline   # unknown, not "offline"
    assert not any("Offline" in line for line in result.summary_lines())


def test_network_checks_run_concurrently():
    async def slow_probe(server, host, timeout):
        await asyncio.sleep(0.2)
        return DnsProbeResult(server, True, 0, 1, 200.0)

    wmi = _network_wmi(dns=("10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4"))
    collector = NetworkCollector(wmi, FakeRegistry(), FakePinger({"192.168.1.1": [1.0]}),
                                 CONFIG.network, dns_probe=slow_probe)

    async def timed():
        loop = asyncio.get_running_loop()
        start = loop.time()
        await collector.collect()
        return loop.time() - start

    assert run(timed()) < 0.6   # four 0.2 s probes in parallel, not 0.8 s in sequence


def test_summary_lines_render_for_every_category(monkeypatch):
    results = [
        run(_disk(FakeWmi({}), monkeypatch=monkeypatch).collect()),
        run(DriverCollector(FakeWmi({}), FakeEvents(), load_catalog(), 7).collect()),
        run(_process_collector([], [])[0].collect()),
        run(NetworkCollector(_network_wmi(), FakeRegistry(), FakePinger({}), CONFIG.network,
                             dns_probe=_fake_probe({})).collect()),
    ]
    for result in results:
        assert all(isinstance(line, str) for line in result.summary_lines())
        assert result.summary_lines()
