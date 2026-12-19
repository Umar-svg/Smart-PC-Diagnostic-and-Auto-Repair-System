"""The fix invoker against SRS Table 33 acceptance criteria (with fakes, no Windows)."""
import time
from dataclasses import replace

import pytest

from smart_pc_diag.application.context import build_context
from smart_pc_diag.application.fix_invoker import FixInvoker
from smart_pc_diag.application.operation_lock import OperationBusyError, OperationLock
from smart_pc_diag.common.models import ActionState, Category, Outcome, Severity
from smart_pc_diag.common.timeutil import iso_before
from smart_pc_diag.config import load_config
from smart_pc_diag.remediation import FixCommand, VerifyResult, create_command
from smart_pc_diag.remediation.base import FixPreview, PlannedChange
from smart_pc_diag.windows import FakeSystemInfo
from smart_pc_diag.windows.network_control import AdapterState
from tests.unit.conftest import make_finding, make_scan
from tests.unit.fakes_remediation import FakeNetwork, FakeRestorePoints, ScriptedUI, fix_context
from tests.unit.test_fixes import GPU, _rollback_setup

GUID = "{11111111-2222-3333-4444-555555555555}"


@pytest.fixture
def make_context(tmp_path):
    made = []

    def build(admin=True, timeout=120):
        config = load_config()
        config = replace(config, remediation=replace(config.remediation, fix_timeout_seconds=timeout))
        ctx = build_context(config, FakeSystemInfo(admin=admin, user="alice"), database_path=":memory:")
        made.append(ctx)
        return ctx
    yield build
    for ctx in made:
        ctx.close()


def eth_network(static=("8.8.4.4",), fail_on=()):
    return FakeNetwork(adapters={"Ethernet0": AdapterState("Ethernet0", True, True, True, GUID,
                                                           ("192.168.1.19",), ("192.168.1.1",))},
                       static_dns={GUID: list(static)}, fail_on=set(fail_on))


def invoker(ctx, tmp_path, ui, network=None, devices=None, restore_points=None):
    fctx = fix_context(network or eth_network(), devices, admin=ctx.is_admin)
    inv = FixInvoker(ctx, ui, command_factory=lambda fid: create_command(fid, fctx),
                     restore_points=restore_points or FakeRestorePoints(),
                     lock=OperationLock(tmp_path / "op.lock"))
    return inv, fctx


def dns_finding(target="Ethernet0", fix_id="FIX-NET-02", **extra):
    return make_finding(fix_id=fix_id, target=target, kind="network.dns_failure",
                        details={"adapter": target, "server": "8.8.4.4", **extra})


def saved(ctx, *findings):
    return ctx.scans.save(make_scan(list(findings))).findings


# -- FR-REM-001: answering "n" changes nothing and records "declined" ----------------

def test_declining_leaves_target_unchanged(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    ui = ScriptedUI(False)
    inv, fctx = invoker(ctx, tmp_path, ui)
    outcome = inv.apply(f.finding_id)
    assert outcome.status == "declined"
    assert fctx.network.static_dns[GUID] == ["8.8.4.4"] and fctx.network.calls == []
    [record] = ctx.actions.history()
    assert record.state is ActionState.DECLINED and record.outcome is Outcome.DECLINED


def test_prompt_states_class_and_undo_before_asking(make_context, tmp_path):
    """NFR-USA-003."""
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    ui = ScriptedUI(False)
    invoker(ctx, tmp_path, ui)[0].apply(f.finding_id)
    assert "Fix class: reversible" in ui.shown[0] and "Undo: Restore the saved static DNS" in ui.shown[0]
    assert "reversible" in ui.questions[0] and "undo:" in ui.questions[0]


# -- FR-REM-002: dry run changes nothing and records nothing --------------------------

def test_dry_run_changes_and_records_nothing(make_context, tmp_path):
    ctx = make_context(admin=False)          # dry-run works without admin rights
    [f] = saved(ctx, dns_finding())
    ui = ScriptedUI()
    inv, fctx = invoker(ctx, tmp_path, ui)
    started = time.perf_counter()
    outcome = inv.apply(f.finding_id, dry_run=True)
    assert outcome.status == "dry-run" and time.perf_counter() - started < 3      # NFR-PER-005
    assert "8.8.4.4  ->  automatic" in ui.shown[0] and ui.questions == []
    assert ctx.actions.history() == [] and fctx.network.calls == []


# -- full success, then undo (FR-REM-003/004/006, NFR-REL-001) ----------------------

def test_apply_then_undo_restores_saved_state(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    inv, fctx = invoker(ctx, tmp_path, ScriptedUI(True, True))
    outcome = inv.apply(f.finding_id)
    assert outcome.status == "applied" and fctx.network.static_dns[GUID] == []
    assert ctx.actions.get(outcome.action_id).state is ActionState.APPLIED
    assert ctx.actions.get_snapshot(outcome.action_id).prior_state["static_servers"] == ["8.8.4.4"]

    undone = inv.undo(outcome.action_id)
    assert undone.status == "undone" and fctx.network.static_dns[GUID] == ["8.8.4.4"]
    assert ctx.actions.get(outcome.action_id).state is ActionState.UNDONE
    assert inv.undo(outcome.action_id).status == "refused"       # cannot undo twice


# -- FR-REM-005: failed check -> rolled back to snapshot values ----------------------

def test_failed_verification_rolls_back(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, make_finding(fix_id="FIX-NET-03", target="Ethernet0",
                                  details={"adapter": "Ethernet0", "gateway": "192.168.1.1"}))
    network = eth_network()            # router never answers -> verification fails
    inv, _ = invoker(ctx, tmp_path, ScriptedUI(True), network=network)
    outcome = inv.apply(f.finding_id)
    assert outcome.status == "rolled back"
    assert network.adapters["Ethernet0"].enabled
    record = ctx.actions.get(outcome.action_id)
    assert record.state is ActionState.ROLLED_BACK and record.outcome is Outcome.ROLLED_BACK


# -- FR-ERR-002: an error or a timeout -> undone, "failed, rolled back" ---------------

def test_error_during_fix_rolls_back(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    network = eth_network(fail_on={"dns_auto"})
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), network=network)[0].apply(f.finding_id)
    assert outcome.status == "rolled back"
    assert ctx.actions.get(outcome.action_id).outcome is Outcome.FAILED_ROLLED_BACK
    assert network.static_dns[GUID] == ["8.8.4.4"]


class SlowCommand(FixCommand):
    fix_id = "FIX-NET-01"

    def __init__(self, ctx, state):
        super().__init__(ctx)
        self.state = state

    def preview(self, finding):
        return FixPreview([PlannedChange("x", "a", "b")])

    def snapshot(self, finding):
        return {"value": self.state["value"]}

    def execute(self, finding, snapshot):
        time.sleep(1.5)

    def verify(self, finding, snapshot):
        return VerifyResult(True, "ok")

    def undo(self, snapshot):
        self.state["value"] = snapshot["value"]
        self.state["undone"] = True


def test_timeout_rolls_back(make_context, tmp_path):
    ctx = make_context(timeout=1)
    [f] = saved(ctx, make_finding(fix_id="FIX-NET-01"))
    state = {"value": "before"}
    inv = FixInvoker(ctx, ScriptedUI(True), command_factory=lambda _id: SlowCommand(fix_context(), state),
                     restore_points=FakeRestorePoints(), lock=OperationLock(tmp_path / "op.lock"))
    outcome = inv.apply(f.finding_id)
    assert outcome.status == "rolled back" and "within 1 s" in outcome.message and state["undone"]
    assert ctx.actions.get(outcome.action_id).outcome is Outcome.FAILED_ROLLED_BACK


# -- FR-ERR-003: undo fails -> "undo failed", manual steps, snapshot kept -------------

def test_failed_rollback_gives_manual_steps_and_keeps_snapshot(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    network = eth_network(fail_on={"dns_auto", "dns_static"})
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), network=network)[0].apply(f.finding_id)
    assert outcome.status == "undo failed" and any("DNS server assignment" in s for s in outcome.manual_steps)
    assert ctx.actions.get(outcome.action_id).state is ActionState.UNDO_FAILED
    assert ctx.actions.get_snapshot(outcome.action_id) is not None


# -- FR-REM-008: restore point failure stops a driver fix before any change ----------

def test_driver_fix_cancelled_without_restore_point(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, make_finding(fix_id="FIX-DRV-02", category=Category.DRIVERS, target=GPU,
                                  details={"device_id": GPU}))
    devices = _rollback_setup()
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), devices=devices,
                      restore_points=FakeRestorePoints(fail=True))[0].apply(f.finding_id)
    assert outcome.status == "cancelled" and "restore point" in outcome.message
    assert devices.drivers[GPU].version == "31.0.15.3623"                     # unchanged
    assert ctx.actions.get(outcome.action_id).state is ActionState.CANCELLED


def test_driver_fix_records_its_restore_point(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, make_finding(fix_id="FIX-DRV-02", category=Category.DRIVERS, target=GPU,
                                  details={"device_id": GPU}))
    points = FakeRestorePoints()
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), devices=_rollback_setup(),
                      restore_points=points)[0].apply(f.finding_id)
    assert outcome.status == "applied" and points.created == [f"Smart PC Diagnostic {outcome.action_id}"]
    assert ctx.actions.get_snapshot(outcome.action_id).restore_point_id == 42


# -- FR-LOG-002: a fix that failed on Ethernet0 is not offered again for Ethernet0 ----

def test_failed_fix_hidden_for_same_target_only(make_context, tmp_path):
    ctx = make_context()
    [f1] = saved(ctx, dns_finding())
    invoker(ctx, tmp_path, ScriptedUI(True), network=eth_network(fail_on={"dns_auto"}))[0].apply(f1.finding_id)

    eth0, wifi = saved(ctx, dns_finding(), dns_finding(target="Wi-Fi"))
    inv, _ = invoker(ctx, tmp_path, ScriptedUI(True, True))
    refused = inv.apply(eth0.finding_id)
    assert refused.status == "refused" and "--force" in refused.message
    assert "already failed" not in inv.apply(wifi.finding_id).message      # other targets still offered
    forced = invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(eth0.finding_id, force=True)
    assert forced.status == "applied"


def test_old_failures_are_forgotten_after_30_days(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    invoker(ctx, tmp_path, ScriptedUI(True), network=eth_network(fail_on={"dns_auto"}))[0].apply(f.finding_id)
    ctx.database.connection.execute("UPDATE action_records SET created_at = ?", (iso_before(31),))
    [fresh] = saved(ctx, dns_finding())
    assert invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(fresh.finding_id).status == "applied"


# -- BR-04 and stale IDs -------------------------------------------------------------

def test_report_only_finding_is_never_fixed_even_with_force(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, make_finding(fix_id=None, severity=Severity.CRITICAL))
    outcome = invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(f.finding_id, force=True)
    assert outcome.status == "refused" and "report-only" in outcome.message
    assert ctx.actions.history() == []


def test_finding_from_an_older_scan_is_refused(make_context, tmp_path):
    ctx = make_context()
    [old] = saved(ctx, dns_finding())
    saved(ctx, dns_finding())
    assert "older scan" in invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(old.finding_id).message


def test_unknown_finding_is_refused(make_context, tmp_path):
    ctx = make_context()
    assert invoker(ctx, tmp_path, ScriptedUI())[0].apply("F-0999").status == "refused"


# -- FR-AUT-002 / 003: rights -------------------------------------------------------

def test_standard_user_cannot_apply_admin_fix_and_nothing_changes(make_context, tmp_path):
    ctx = make_context(admin=False)
    [f] = saved(ctx, dns_finding())
    inv, fctx = invoker(ctx, tmp_path, ScriptedUI(True))
    outcome = inv.apply(f.finding_id)
    assert outcome.status == "refused" and "administrator" in outcome.message
    assert fctx.network.static_dns[GUID] == ["8.8.4.4"] and ctx.actions.history() == []


def test_undo_needs_the_same_rights_as_the_fix(make_context, tmp_path):
    admin_ctx = make_context(admin=True)
    [f] = saved(admin_ctx, dns_finding())
    inv, fctx = invoker(admin_ctx, tmp_path, ScriptedUI(True))
    action_id = inv.apply(f.finding_id).action_id
    admin_ctx.system = FakeSystemInfo(admin=False, user="alice")       # same log, now not elevated
    outcome = FixInvoker(admin_ctx, ScriptedUI(True),
                         command_factory=lambda fid: create_command(fid, fctx),
                         restore_points=FakeRestorePoints(),
                         lock=OperationLock(tmp_path / "op.lock")).undo(action_id)
    assert outcome.status == "refused" and "administrator" in outcome.message


# -- FR-ERR-004 and FR-REM-010 -------------------------------------------------------

def test_unwritable_audit_log_blocks_fixes(make_context, tmp_path, monkeypatch):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    monkeypatch.setattr(ctx.database, "is_writable", lambda: False)
    inv, fctx = invoker(ctx, tmp_path, ScriptedUI(True))
    assert inv.apply(f.finding_id).status == "refused" and fctx.network.calls == []


def test_only_one_change_at_a_time(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    with OperationLock(tmp_path / "op.lock"):                  # another fix is "running"
        outcome = invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(f.finding_id)
    assert outcome.status == "refused" and "Another fix" in outcome.message


def test_lock_is_released_after_use(tmp_path):
    lock = OperationLock(tmp_path / "op.lock")
    with lock:
        with pytest.raises(OperationBusyError):
            OperationLock(tmp_path / "op.lock").acquire()
    with OperationLock(tmp_path / "op.lock"):
        pass


# -- BR-02: no snapshot, no fix --------------------------------------------------------

def test_snapshot_failure_cancels_before_any_change(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    network = eth_network()
    inv, fctx = invoker(ctx, tmp_path, ScriptedUI(True), network=network)
    network.static_dns[GUID] = []          # changes between preview and snapshot -> snapshot refuses
    outcome = inv.apply(f.finding_id)
    assert outcome.status in ("refused", "cancelled") and fctx.network.calls == []


# -- undo edge cases -------------------------------------------------------------------

def test_expired_snapshot_cannot_be_undone(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    inv, _ = invoker(ctx, tmp_path, ScriptedUI(True, True))
    action_id = inv.apply(f.finding_id).action_id
    ctx.database.connection.execute("UPDATE snapshots SET expires_at = ?", (iso_before(1),))
    assert inv.undo(action_id).status == "expired"
    assert ctx.actions.get(action_id).state is ActionState.EXPIRED


def test_undo_declined_and_failed(make_context, tmp_path):
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    network = eth_network()
    inv, _ = invoker(ctx, tmp_path, ScriptedUI(True, False, True), network=network)
    action_id = inv.apply(f.finding_id).action_id
    assert inv.undo(action_id).status == "declined"
    network.fail_on.add("dns_static")
    failed = inv.undo(action_id)
    assert failed.status == "undo failed" and failed.manual_steps
    assert ctx.actions.get(action_id).state is ActionState.UNDO_FAILED


def test_every_step_is_in_the_audit_journal(make_context, tmp_path):
    """FR-LOG-001."""
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    action_id = invoker(ctx, tmp_path, ScriptedUI(True))[0].apply(f.finding_id).action_id
    events = [e.event_type for e in ctx.journal.events_for_action(int(action_id[2:]))]
    assert events[0] == "fix proposed" and "fix executed" in events and "verification" in events
    assert events.count("state change") == 5        # confirmed, snapshot saved, applying, verifying, applied


def test_test_hook_forces_rollback(make_context, tmp_path, monkeypatch):
    """SRS Table 33, FR-REM-005: 'with a test hook that makes verification fail'."""
    monkeypatch.setenv("SMART_PC_DIAG_TEST_FAIL_VERIFY", "1")
    ctx = make_context()
    [f] = saved(ctx, dns_finding())
    network = eth_network()
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), network=network)[0].apply(f.finding_id)
    assert outcome.status == "rolled back" and "test hook" in outcome.message
    assert network.static_dns[GUID] == ["8.8.4.4"]


def test_test_hook_pause_is_bounded(monkeypatch):
    from smart_pc_diag.application.fix_invoker import _test_pause_seconds
    monkeypatch.setenv("SMART_PC_DIAG_TEST_PAUSE_AFTER_EXECUTE", "999")
    assert _test_pause_seconds() == 60
    monkeypatch.setenv("SMART_PC_DIAG_TEST_PAUSE_AFTER_EXECUTE", "abc")
    assert _test_pause_seconds() == 0
