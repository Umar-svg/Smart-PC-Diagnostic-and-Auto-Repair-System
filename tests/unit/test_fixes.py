"""Each of the eight fix commands against fake receivers.

For every reversible fix: snapshot -> execute -> verify -> undo -> the state
equals the snapshot again (NFR-REL-001 at unit-test level).
"""
import os
import time
from dataclasses import replace

import pytest

from smart_pc_diag.common.catalogue import FIX_CATALOGUE
from smart_pc_diag.common.errors import SmartPcDiagError, WindowsApiError
from smart_pc_diag.common.models import Category, Evidence, Finding, Severity
from smart_pc_diag.common.paths import drive_of
from smart_pc_diag.remediation import (
    FixCommand, FixNotApplicableError, create_command, register, registered_fix_ids,
)
from smart_pc_diag.windows.device_control import DeviceState, DriverPackage, InstalledDriver, version_key
from smart_pc_diag.windows.network_control import AdapterState
from smart_pc_diag.windows.process_control import ProcessInfo
from tests.unit.fakes_remediation import (
    FakeDevices, FakeNetwork, FakeProcesses, fix_context,
)

NOW = "2026-12-09T17:00:00+00:00"
GUID = "{11111111-2222-3333-4444-555555555555}"


def finding(fix_id, target="Ethernet", category=Category.NETWORK, **details):
    return Finding(category=category, severity=Severity.WARNING, title="t", explanation="x.",
                   target=target, fix_id=fix_id, details=details, finding_id="F-0001",
                   evidence=[Evidence("src", NOW, "d")])


def run_fix(command, f):
    preview = command.preview(f)
    snap = command.snapshot(f)
    command.execute(f, snap)
    return preview, snap, command.verify(f, snap)


# -- registry (NFR-MNT-002) --------------------------------------------------------

def test_every_catalogue_fix_has_exactly_one_command():
    assert registered_fix_ids() == sorted(FIX_CATALOGUE)


def test_registry_rejects_unknown_ids():
    class Bogus(FixCommand):
        fix_id = "FIX-ZZZ-99"

    with pytest.raises(SmartPcDiagError):
        register(Bogus)
    with pytest.raises(SmartPcDiagError):
        create_command("FIX-ZZZ-99", fix_context())


# -- network -------------------------------------------------------------------

def eth(**kw):
    base = AdapterState("Ethernet", True, True, True, GUID, ("192.168.1.19",), ("192.168.1.1",))
    return replace(base, **kw)


def test_net01_flush_has_nothing_to_restore():
    net = FakeNetwork()
    command = create_command("FIX-NET-01", fix_context(net))
    _p, snap, check = run_fix(command, finding("FIX-NET-01"))
    assert snap == {} and check.ok and net.calls == ["flush"]
    command.undo(snap)   # no-op, must not raise


def test_net02_reset_dns_and_undo_restores_exact_list():
    net = FakeNetwork(adapters={"Ethernet": eth()}, static_dns={GUID: ["8.8.4.4", "1.1.1.1"]})
    command = create_command("FIX-NET-02", fix_context(net))
    preview, snap, check = run_fix(command, finding("FIX-NET-02", adapter="Ethernet"))
    assert "8.8.4.4, 1.1.1.1" in preview.changes[0].current and check.ok
    assert net.static_dns[GUID] == []
    command.undo(snap)
    assert net.static_dns[GUID] == ["8.8.4.4", "1.1.1.1"] and command.verify_undo(snap).ok


def test_net02_not_applicable_when_already_automatic():
    net = FakeNetwork(adapters={"Ethernet": eth()})
    with pytest.raises(FixNotApplicableError, match="already"):
        create_command("FIX-NET-02", fix_context(net)).preview(finding("FIX-NET-02", adapter="Ethernet"))


def test_net03_restart_adapter_verify_uses_the_router():
    net = FakeNetwork(adapters={"Ethernet": eth()}, reachable={"192.168.1.1"})
    command = create_command("FIX-NET-03", fix_context(net))
    _p, snap, check = run_fix(command, finding("FIX-NET-03", adapter="Ethernet", gateway="192.168.1.1"))
    assert check.ok and net.calls == ["enable=False", "enable=True"]
    net.reachable.clear()
    assert not command.verify(finding("FIX-NET-03"), snap).ok      # router still dead -> rollback
    command.undo(snap)
    assert net.adapters["Ethernet"].enabled and command.verify_undo(snap).ok


def test_net04_renew_dhcp_fixes_apipa():
    net = FakeNetwork(adapters={"Ethernet": eth(ipv4_addresses=("169.254.7.7",))})
    command = create_command("FIX-NET-04", fix_context(net))
    _p, snap, check = run_fix(command, finding("FIX-NET-04", adapter="Ethernet"))
    assert check.ok and snap["ipv4"] == ["169.254.7.7"]
    net.dhcp_gives = ("169.254.8.8",)
    command.execute(finding("FIX-NET-04"), snap)
    assert not command.verify(finding("FIX-NET-04"), snap).ok


def test_missing_adapter_is_not_applicable():
    with pytest.raises(FixNotApplicableError):
        create_command("FIX-NET-03", fix_context(FakeNetwork())).preview(finding("FIX-NET-03", adapter="Gone"))


# -- processes -------------------------------------------------------------------

def hung_process(user="PC\\alice"):
    return ProcessInfo(13, "frozen.exe", "C:\\apps\\frozen.exe", ("C:\\apps\\frozen.exe", "--doc", "a.txt"),
                       "C:\\apps", 1000.0, user)


def test_prc01_end_and_restart_with_same_arguments():
    procs = FakeProcesses(running={13: hung_process()})
    command = create_command("FIX-PRC-01", fix_context(processes=procs, admin=False))
    f = finding("FIX-PRC-01", target="C:\\apps\\frozen.exe", category=Category.PROCESSES,
                pid=13, name="frozen.exe")
    assert not command.needs_admin(f)                                  # own process (FR-AUT-004)
    preview, snap, check = run_fix(command, f)
    assert any("unsaved work" in w for w in preview.warnings) and check.ok   # BR-06
    command.undo(snap)
    assert procs.started == [("C:\\apps\\frozen.exe", ("--doc", "a.txt"), "C:\\apps")]


def test_prc01_other_users_process_needs_admin_and_reused_pid_is_refused():
    procs = FakeProcesses(running={13: hung_process(user="PC\\bob")})
    command = create_command("FIX-PRC-01", fix_context(processes=procs, admin=False))
    assert command.needs_admin(finding("FIX-PRC-01", pid=13, name="frozen.exe"))
    procs.running[13] = replace(hung_process(), name="explorer.exe")    # PID reused by another program
    with pytest.raises(FixNotApplicableError, match="no longer running"):
        command.preview(finding("FIX-PRC-01", pid=13, name="frozen.exe"))


# -- drivers ---------------------------------------------------------------------

GPU = "PCI\\VEN_10DE&DEV_1\\4&1"


def devices_with_gpu(code=43):
    return FakeDevices(devices={GPU: DeviceState(GPU, True, code, "GeForce", "Display")})


def test_drv01_restart_device_and_restore_point_flag():
    devices = devices_with_gpu()
    command = create_command("FIX-DRV-01", fix_context(devices=devices))
    assert command.restore_point_required
    _p, snap, check = run_fix(command, finding("FIX-DRV-01", category=Category.DRIVERS, device_id=GPU))
    assert check.ok and snap["enabled"] is True
    devices.code_after_restart = 43
    command.execute(finding("FIX-DRV-01"), snap)
    assert not command.verify(finding("FIX-DRV-01"), snap).ok
    command.undo(snap)
    assert command.verify_undo(snap).ok


def test_correlated_finding_resolves_single_display_device_or_refuses_to_guess():
    devices = devices_with_gpu()
    command = create_command("FIX-DRV-01", fix_context(devices=devices))
    assert command.snapshot(finding("FIX-DRV-01", device_class="Display"))["device_id"] == GPU
    devices.devices["PCI\\OTHER"] = DeviceState("PCI\\OTHER", True, 0, "Intel UHD", "Display")
    with pytest.raises(FixNotApplicableError, match="will not guess"):
        command.preview(finding("FIX-DRV-01", device_class="Display"))


def _rollback_setup():
    devices = devices_with_gpu()
    devices.drivers[GPU] = InstalledDriver(GPU, "oem42.inf", "31.0.15.3623", "PCI\\VEN_10DE&DEV_1")
    store = "C:\\Windows\\System32\\DriverStore\\FileRepository"
    devices.packages = [
        DriverPackage("oem42.inf", f"{store}\\nv_dispi.inf_amd64_new\\nv_dispi.inf", "31.0.15.3623"),
        DriverPackage("oem17.inf", f"{store}\\nv_dispi.inf_amd64_old\\nv_dispi.inf", "30.0.14.9649"),
        DriverPackage("oem12.inf", f"{store}\\nv_dispi.inf_amd64_older\\nv_dispi.inf", "27.21.14.5671"),
        DriverPackage("oem50.inf", f"{store}\\realtek.inf_amd64\\realtek.inf", "1.0"),
    ]
    return devices


def test_drv02_rolls_back_to_newest_older_package_and_undo_reinstalls_current():
    devices = _rollback_setup()
    command = create_command("FIX-DRV-02", fix_context(devices=devices))
    preview, snap, check = run_fix(command, finding("FIX-DRV-02", device_id=GPU))
    assert "30.0.14.9649" in preview.changes[0].new and check.ok
    assert devices.drivers[GPU].version == "30.0.14.9649"
    command.undo(snap)
    assert devices.drivers[GPU].version == "31.0.15.3623" and command.verify_undo(snap).ok


def test_drv02_not_applicable_without_older_package():
    devices = _rollback_setup()
    devices.packages = devices.packages[:1]
    with pytest.raises(FixNotApplicableError, match="No earlier version"):
        create_command("FIX-DRV-02", fix_context(devices=devices)).preview(finding("FIX-DRV-02", device_id=GPU))


def test_version_ordering_is_numeric():
    assert version_key("31.0.15.3623") > version_key("30.0.14.9649") > version_key("9.9")
    assert version_key("1.x") == (1, 0)


# -- disk: real files in a temporary folder ------------------------------------------

def _make_old(path, content=b"x" * 10, age_hours=48):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    old = time.time() - age_hours * 3600
    os.utime(path, (old, old))


@pytest.fixture
def temp_setup(tmp_path, monkeypatch):
    temp = tmp_path / "Temp"
    _make_old(temp / "a.tmp")
    _make_old(temp / "sub" / "b.log")
    _make_old(temp / "fresh.tmp", age_hours=1)                 # changed recently: must stay
    outside = tmp_path / "Documents" / "thesis.docx"
    _make_old(outside, b"precious")
    try:
        (temp / "link_to_docs").symlink_to(tmp_path / "Documents", target_is_directory=True)
    except OSError:
        pass                                                     # no symlink rights: link part skipped
    monkeypatch.setenv("SPD_FAKE_TEMP", str(temp))
    from smart_pc_diag.config import load_config
    config = load_config()
    config = replace(config, remediation=replace(config.remediation, temp_folders=("%SPD_FAKE_TEMP%",)))
    command = create_command("FIX-DSK-01", fix_context(config=config))
    drive = drive_of(str(temp))            # "C:" on Windows, "" on Linux
    return temp, outside, command, finding("FIX-DSK-01", target=drive, category=Category.DISK, drive=drive)


def test_dsk01_moves_only_old_files_inside_temp_and_undo_brings_them_back(temp_setup):
    temp, outside, command, f = temp_setup
    preview, snap, check = run_fix(command, f)
    assert "2 file(s)" in preview.changes[0].current and check.ok
    assert not (temp / "a.tmp").exists() and not (temp / "sub" / "b.log").exists()
    assert (temp / "fresh.tmp").exists()                                     # too new
    assert outside.read_bytes() == b"precious"                               # link not followed
    assert (os.path.exists(os.path.join(snap["quarantine"], "manifest.json")))

    command.undo(snap)
    assert (temp / "a.tmp").read_bytes() == b"x" * 10 and (temp / "sub" / "b.log").exists()
    assert command.verify_undo(snap).ok


def test_dsk01_undo_keeps_quarantined_copy_when_name_was_reused(temp_setup):
    temp, _outside, command, f = temp_setup
    _p, snap, _c = run_fix(command, f)
    (temp / "a.tmp").write_bytes(b"new file by an app")
    command.undo(snap)
    assert (temp / "a.tmp").read_bytes() == b"new file by an app"        # never overwritten
    result = command.verify_undo(snap)
    assert result.ok and "kept in quarantine" in result.detail


def test_dsk01_nothing_old_enough_is_not_applicable(tmp_path, monkeypatch):
    temp = tmp_path / "Temp"
    _make_old(temp / "fresh.tmp", age_hours=1)
    monkeypatch.setenv("SPD_FAKE_TEMP", str(temp))
    from smart_pc_diag.config import load_config
    config = load_config()
    config = replace(config, remediation=replace(config.remediation, temp_folders=("%SPD_FAKE_TEMP%",)))
    with pytest.raises(FixNotApplicableError):
        create_command("FIX-DSK-01", fix_context(config=config)).preview(
            finding("FIX-DSK-01", category=Category.DISK, drive=drive_of(str(temp))))


def test_manual_recovery_steps_exist_for_every_fix():
    for fix_id in registered_fix_ids():
        steps = create_command(fix_id, fix_context()).manual_recovery({"adapter": "Ethernet", "roots": []})
        assert steps and all(isinstance(s, str) and s for s in steps)


def test_receiver_errors_propagate_for_the_invoker_to_handle():
    net = FakeNetwork(adapters={"Ethernet": eth()}, fail_on={"enable=True"})
    command = create_command("FIX-NET-03", fix_context(net))
    snap = command.snapshot(finding("FIX-NET-03", adapter="Ethernet"))
    with pytest.raises(WindowsApiError):
        command.execute(finding("FIX-NET-03"), snap)
