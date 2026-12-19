"""The parts of the Windows adapters that can be tested on any OS, plus read-only guarantees."""
import json
import sys
from pathlib import Path

import pytest

from smart_pc_diag.common.errors import WindowsApiError
from smart_pc_diag.knowledge.error_codes import BUNDLED_PATH, load_catalog, parse_catalog
from smart_pc_diag.windows.event_log import build_query_script, parse_events
from smart_pc_diag.windows.powershell import parse_json_output, quote
from smart_pc_diag.windows.registry import split_name_servers
from smart_pc_diag.windows.wmi_client import WindowsWmiClient, as_int, as_list, escape_wql_string

not_windows = pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows guard")


def test_powershell_quoting_doubles_single_quotes():
    assert quote("O'Brien") == "'O''Brien'"


def test_powershell_json_parsing():
    assert parse_json_output("") == []
    assert parse_json_output('[{"a": 1}]') == [{"a": 1}]
    with pytest.raises(WindowsApiError):
        parse_json_output("Get-WinEvent : error")


def test_event_query_script_filters_by_provider_id_and_level():
    script = build_query_script("System", "Display", 7, None, [4101])
    assert "ProviderName='Display'" in script and "Id=4101" in script
    assert "AddDays(-7)" in script and "Level=" not in script
    assert "Level=1,2" in build_query_script("System", "disk", 7, [1, 2], None)
    with pytest.raises(WindowsApiError):
        build_query_script("System", "disk", 0, None, None)


def test_event_parsing_handles_single_object_and_bad_rows():
    raw = json.loads('[{"ProviderName":"Display","Id":4101,"Level":3,'
                     '"TimeCreated":"2026-12-08T09:15:02.1234567Z","Data":["nvlddmkm",""]},'
                     '{"ProviderName":"broken"}]')
    [record] = parse_events("System", raw)
    assert record.event_id == 4101 and record.time_created == "2026-12-08T09:15:02+00:00"
    assert record.properties == ("nvlddmkm", "")
    assert len(parse_events("System", raw[0])) == 1          # PowerShell's single-item form


def test_wmi_helpers():
    assert escape_wql_string("PCI\\VEN_1'x") == "PCI\\\\VEN_1\\'x"
    assert as_int("274877906944") == 274877906944 and as_int(None, -1) == -1
    assert as_int(True) is None and as_int("n/a") is None
    assert as_list(None) == [] and as_list(("a",)) == ["a"] and as_list("a") == ["a"]


def test_wmi_client_refuses_anything_but_select():
    with pytest.raises(WindowsApiError, match="SELECT"):
        WindowsWmiClient().query("DELETE FROM Win32_Process")


def test_registry_name_server_split():
    assert split_name_servers("8.8.8.8,1.1.1.1") == ["8.8.8.8", "1.1.1.1"]
    assert split_name_servers(" 10.0.0.1 10.0.0.2 ") == ["10.0.0.1", "10.0.0.2"]
    assert split_name_servers("") == []


@not_windows
def test_real_adapters_refuse_to_run_off_windows():
    from smart_pc_diag.windows.desktop import Win32HungWindowDetector
    from smart_pc_diag.windows.icmp import WindowsIcmpPinger
    from smart_pc_diag.windows.registry import WinRegRegistryReader
    with pytest.raises(WindowsApiError):
        WindowsIcmpPinger().ping("192.168.1.1", 2)
    with pytest.raises(WindowsApiError):
        Win32HungWindowDetector().hung_process_ids()
    with pytest.raises(WindowsApiError):
        WinRegRegistryReader().static_dns_servers("{11111111-2222-3333-4444-555555555555}")


def test_psutil_process_source_works_on_this_machine():
    from smart_pc_diag.windows.processes import PsutilProcessSource
    source = PsutilProcessSource()
    samples = source.sample()
    assert samples and source.logical_cpu_count() >= 1 and source.total_memory_bytes() > 0
    import os
    assert os.getpid() in samples


# -- error-code catalogue --------------------------------------------------------

def test_bundled_catalog():
    catalog = load_catalog()
    assert catalog.source == "bundled" and "turned off" in catalog.meaning(22)
    assert "does not have a description" in catalog.meaning(77)


def test_valid_cache_wins_and_damaged_cache_is_ignored(tmp_path):
    cache = tmp_path / "codes.json"
    cache.write_text(json.dumps({"source": "learn.microsoft.com", "codes": {"10": "Cannot start."}}))
    assert load_catalog(cache).meaning(10) == "Cannot start."
    cache.write_text("{broken")
    assert load_catalog(cache).source == "bundled"
    cache.write_text(json.dumps({"codes": {"500": "x"}}))
    assert load_catalog(cache).source == "bundled"


def test_catalog_validation():
    with pytest.raises(ValueError):
        parse_catalog({"codes": {}})
    assert len(parse_catalog(json.loads(BUNDLED_PATH.read_text())).codes) >= 30


# -- read-only scanning (FR-SCN-014, inspection aid) -----------------------------

COLLECTION = Path(__file__).resolve().parents[2] / "src" / "smart_pc_diag" / "collection"
FORBIDDEN = ["subprocess", "shutil", "os.remove", "os.unlink", "rmtree", "SetValue",
             "Set-", "Remove-", "Disable-", "Enable-", "netsh", "pnputil", "ipconfig"]


@pytest.mark.parametrize("path", sorted(COLLECTION.glob("*.py")), ids=lambda p: p.name)
def test_collectors_contain_no_modifying_calls(path):
    text = path.read_text(encoding="utf-8")
    assert not [word for word in FORBIDDEN if word in text]


# -- COM lifetime in the real WMI client (fake pythoncom / win32com modules) ------

class _ComTracker:
    """Fake pythoncom that records how many fake COM objects are alive at CoUninitialize."""

    def __init__(self):
        self.live = 0
        self.leaked_at_uninit = []

    def CoInitialize(self):
        pass

    def CoUninitialize(self):
        self.leaked_at_uninit.append(self.live)


def _install_fake_com(monkeypatch, fail_with=None):
    import types
    tracker = _ComTracker()

    class ComObject:
        def __init__(self):
            tracker.live += 1

        def __del__(self):
            tracker.live -= 1

    class Prop(ComObject):
        def __init__(self, name, value):
            super().__init__()
            self.Name, self.Value = name, value

    class Item(ComObject):
        @property
        def Properties_(self):
            return [Prop("Name", "C:"), Prop("Size", "123"), Prop("Flags", (1, 2))]

    class Results(ComObject):
        def __iter__(self):
            if fail_with is not None:
                self.keep = Item()
                raise fail_with
            return iter([Item(), Item()])

    class Service(ComObject):
        def ExecQuery(self, wql, language, flags):
            assert language == "WQL" and flags == 0x30
            return Results()

    class Locator(ComObject):
        def ConnectServer(self, host, namespace):
            return Service()

    client = types.ModuleType("win32com.client")
    client.Dispatch = lambda progid: Locator()
    package = types.ModuleType("win32com")
    package.client = client
    monkeypatch.setitem(sys.modules, "pythoncom", tracker)
    monkeypatch.setitem(sys.modules, "win32com", package)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    return tracker


def test_wmi_releases_com_objects_before_uninitialize(monkeypatch):
    tracker = _install_fake_com(monkeypatch)
    rows = WindowsWmiClient().query("SELECT Name, Size FROM Win32_LogicalDisk")
    assert rows == [{"Name": "C:", "Size": "123", "Flags": (1, 2)}] * 2
    assert tracker.leaked_at_uninit == [0]


class FakeComError(Exception):
    """Shaped like pywintypes.com_error: hresult + excepinfo with the WMI SCODE at [5]."""

    def __init__(self, hresult, scode):
        super().__init__("Exception occurred.")
        self.hresult = hresult
        self.excepinfo = (0, "SWbemServicesEx", "Generic failure", None, 0, scode)


def test_wmi_access_denied_found_in_excepinfo_and_com_released(monkeypatch):
    # DISP_E_EXCEPTION outside, WBEM_E_ACCESS_DENIED (signed) inside, as pywin32 reports it
    tracker = _install_fake_com(monkeypatch, fail_with=FakeComError(-2147352567, -2147217405))
    from smart_pc_diag.common.errors import AccessDeniedError
    with pytest.raises(AccessDeniedError) as info:
        WindowsWmiClient().query("SELECT * FROM MSStorageDriver_FailurePredictStatus", "root\\wmi")
    assert tracker.leaked_at_uninit == [0]
    assert info.value.__cause__ is None and info.value.__context__ is None


def test_other_wmi_errors_are_not_reported_as_access_denied(monkeypatch):
    _install_fake_com(monkeypatch, fail_with=FakeComError(-2147352567, -2147217392))  # invalid class
    from smart_pc_diag.common.errors import AccessDeniedError
    with pytest.raises(WindowsApiError) as info:
        WindowsWmiClient().query("SELECT * FROM Nope")
    assert not isinstance(info.value, AccessDeniedError)


def test_event_text_with_windows_line_breaks_is_flattened():
    from smart_pc_diag.windows.event_log import clean_text
    raw = {"ProviderName": "Service Control Manager", "Id": 7026, "Level": 2,
           "TimeCreated": "2026-12-09T16:42:06.0000000Z", "Data": ["\r\nvmci\r\nvsock\r\n"]}
    [record] = parse_events("System", raw)
    assert record.properties == ("vmci vsock",)
    assert clean_text("  a\r\n  b\t") == "a b"


# -- Phase 4 change adapters: the parts that can be checked off Windows ----------------

def test_only_allow_listed_system_tools_from_system32():
    from smart_pc_diag.windows.commands import tool_path
    assert tool_path("pnputil").lower().endswith("system32\\pnputil.exe")
    with pytest.raises(WindowsApiError):
        tool_path("cmd")                     # not on the allow-list
    with pytest.raises(WindowsApiError):
        tool_path("..\\evil")


def test_restore_point_skipped_by_windows_counts_as_failure():
    from smart_pc_diag.windows.restore_point import SKIPPED_MARKER, build_script, parse_result
    assert parse_result("WARNING text\n57\n") == 57
    with pytest.raises(WindowsApiError, match="24 hours"):
        parse_result(SKIPPED_MARKER)
    with pytest.raises(WindowsApiError):
        parse_result("")
    assert "'Smart PC Diagnostic A-0001 it''s'" in build_script("Smart PC Diagnostic A-0001 it's")


@pytest.mark.parametrize("bad", ["", "Eth\"; Remove-Item C:\\", "a\nb", "x'y"])
def test_suspicious_adapter_names_are_refused(bad):
    from smart_pc_diag.windows.network_control import check_adapter_name
    with pytest.raises(WindowsApiError):
        check_adapter_name(bad)


def test_dns_server_list_must_be_ip_addresses():
    from smart_pc_diag.windows.network_control import check_ip_list
    assert check_ip_list(["8.8.8.8", "2001:4860:4860::8888"])
    with pytest.raises(ValueError):
        check_ip_list(["8.8.8.8; calc"])


@pytest.mark.parametrize("bad", ["", "PCI\\x\"", "a\r\nb"])
def test_suspicious_device_ids_are_refused(bad):
    from smart_pc_diag.windows.device_control import check_device_id
    with pytest.raises(WindowsApiError):
        check_device_id(bad)


@not_windows
def test_change_adapters_refuse_to_run_off_windows():
    from smart_pc_diag.windows.commands import run_tool
    from smart_pc_diag.windows.device_control import WindowsDeviceControl
    with pytest.raises(WindowsApiError):
        run_tool("ipconfig", ["/flushdns"])
    with pytest.raises(WindowsApiError):
        WindowsDeviceControl(None).install_driver("PCI\\X", "C:\\x.inf")
