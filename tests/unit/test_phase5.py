"""Phase 5: crash recovery (FR-ERR-005), retention (Table 30), failed-fix note (FR-LOG-002),
administrator purge (FR-LOG-005)."""
import sqlite3
import time
from dataclasses import replace
from datetime import timedelta

import pytest

from smart_pc_diag.application.context import build_context
from smart_pc_diag.application.fix_invoker import FixInvoker
from smart_pc_diag.application.maintenance import run_maintenance
from smart_pc_diag.application.operation_lock import OperationLock
from smart_pc_diag.common.models import ActionState, Outcome, Snapshot
from smart_pc_diag.common.timeutil import iso_after, iso_before, utc_now, utc_now_iso
from smart_pc_diag.config import load_config
from smart_pc_diag.presentation.cli import ExitCode, main
from smart_pc_diag.remediation import create_command
from smart_pc_diag.windows import FakeSystemInfo
from smart_pc_diag.windows.network_control import AdapterState
from tests.unit.conftest import make_action, make_finding, make_scan
from tests.unit.fakes_remediation import FakeNetwork, FakeRestorePoints, ScriptedUI, fix_context

GUID = "{11111111-2222-3333-4444-555555555555}"


@pytest.fixture
def ctx(tmp_path, isolated_data_dir):
    context = build_context(load_config(), FakeSystemInfo(admin=True, user="alice"), database_path=":memory:")
    yield context
    context.close()


def network_with_dns(servers):
    return FakeNetwork(adapters={"Ethernet0": AdapterState("Ethernet0", True, True, True, GUID)},
                       static_dns={GUID: list(servers)})


def interrupted_dns_fix(ctx, state=ActionState.APPLYING, needs_admin=True):
    """An action left half-done: the DNS was already reset when the program was killed."""
    action = ctx.actions.create(make_action(target="Ethernet0"))
    for step in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED):
        ctx.actions.transition(action.action_id, step)
    ctx.actions.save_snapshot(Snapshot(action.action_id, {
        "adapter": "Ethernet0", "guid": GUID, "static_servers": ["8.8.4.4"], "_needs_admin": needs_admin},
        utc_now_iso(), iso_after(30)))
    if state in (ActionState.APPLYING, ActionState.VERIFYING):
        ctx.actions.transition(action.action_id, ActionState.APPLYING)
    if state is ActionState.VERIFYING:
        ctx.actions.transition(action.action_id, ActionState.VERIFYING)
    return action.action_id


def invoker(ctx, tmp_path, ui, network):
    fctx = fix_context(network, admin=ctx.is_admin)
    return FixInvoker(ctx, ui, command_factory=lambda fid: create_command(fid, fctx),
                      restore_points=FakeRestorePoints(), lock=OperationLock(tmp_path / "op.lock"))


# -- FR-ERR-005 (Table 33): restart after a crash offers undo; accepting restores DNS ------

def test_interrupted_fix_is_offered_for_undo_and_accepting_restores(ctx, tmp_path):
    action_id = interrupted_dns_fix(ctx)
    network = network_with_dns([])                       # the fix had already reset DNS
    assert [a.action_id for a in run_maintenance(ctx).unfinished] == [action_id]

    ui = ScriptedUI(True)
    outcome = invoker(ctx, tmp_path, ui, network).recover(action_id)
    assert action_id in ui.questions[0] and "interrupted" in ui.questions[0]
    assert outcome.status == "rolled back" and network.static_dns[GUID] == ["8.8.4.4"]
    record = ctx.actions.get(action_id)
    assert record.state is ActionState.ROLLED_BACK and record.outcome is Outcome.FAILED_ROLLED_BACK
    assert run_maintenance(ctx).unfinished == []


def test_declining_recovery_leaves_it_for_next_time(ctx, tmp_path):
    action_id = interrupted_dns_fix(ctx, ActionState.VERIFYING)
    outcome = invoker(ctx, tmp_path, ScriptedUI(False), network_with_dns([])).recover(action_id)
    assert outcome.status == "declined" and ctx.actions.get(action_id).state is ActionState.VERIFYING


@pytest.mark.parametrize("state", [ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED])
def test_crash_before_the_change_is_just_cancelled(ctx, tmp_path, state):
    action = ctx.actions.create(make_action())
    ctx.actions.transition(action.action_id, ActionState.CONFIRMED)
    if state is ActionState.SNAPSHOT_SAVED:
        ctx.actions.transition(action.action_id, ActionState.SNAPSHOT_SAVED)
    ui = ScriptedUI()
    outcome = invoker(ctx, tmp_path, ui, network_with_dns([])).recover(action.action_id)
    assert outcome.status == "cancelled" and ui.questions == []          # nothing to ask
    assert ctx.actions.get(action.action_id).state is ActionState.CANCELLED


def test_recovery_needs_admin_when_the_fix_did(ctx, tmp_path):
    action_id = interrupted_dns_fix(ctx)
    ctx.system = FakeSystemInfo(admin=False, user="alice")
    outcome = invoker(ctx, tmp_path, ScriptedUI(True), network_with_dns([])).recover(action_id)
    assert outcome.status == "refused" and "administrator" in outcome.message


def test_cli_start_up_prompts_for_interrupted_actions(ctx, capsys, monkeypatch):
    action_id = interrupted_dns_fix(ctx)
    network = network_with_dns([])
    ctx.fix_context_factory = lambda config, system: fix_context(network, config=config)
    ctx.restore_point_factory = FakeRestorePoints
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    assert main(["history"], context=ctx) == ExitCode.OK
    assert f"Recovery of {action_id}: rolled back" in capsys.readouterr().out
    assert network.static_dns[GUID] == ["8.8.4.4"]


# -- Table 30: snapshot expiry ------------------------------------------------------------

def _applied_action(ctx, expires_at, fix_id="FIX-NET-02", prior=None):
    action = ctx.actions.create(make_action(fix_id=fix_id))
    for step in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED, ActionState.APPLYING,
                 ActionState.VERIFYING):
        ctx.actions.transition(action.action_id, step)
    ctx.actions.save_snapshot(Snapshot(action.action_id, prior or {}, utc_now_iso(), expires_at))
    ctx.actions.transition(action.action_id, ActionState.APPLIED, Outcome.SUCCESS)
    return action.action_id


def test_expired_snapshots_are_deleted_and_actions_expire(ctx):
    old = _applied_action(ctx, iso_before(1))
    fresh = _applied_action(ctx, iso_after(10))
    report = run_maintenance(ctx)
    assert report.expired_actions == [old]
    assert ctx.actions.get(old).state is ActionState.EXPIRED and ctx.actions.get_snapshot(old) is None
    assert ctx.actions.get(fresh).state is ActionState.APPLIED


def test_undo_failed_snapshot_is_never_deleted(ctx):
    action_id = _applied_action(ctx, iso_before(1))
    ctx.actions.transition(action_id, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED)
    run_maintenance(ctx)
    assert ctx.actions.get_snapshot(action_id) is not None
    with pytest.raises(Exception):
        ctx.actions.delete_snapshot(action_id)


# -- Table 30: quarantine retention ---------------------------------------------------------

def _quarantine_folder(ctx, days_old):
    stamp = (utc_now() - timedelta(days=days_old)).strftime("%Y%m%dT%H%M%S")
    folder = ctx.config.quarantine_dir / f"{stamp}-abcd1234"
    (folder / "0").mkdir(parents=True)
    (folder / "0" / "old.tmp").write_bytes(b"x")
    return folder


def test_expired_quarantine_is_deleted_and_its_fix_expires(ctx):
    old = _quarantine_folder(ctx, 15)
    young = _quarantine_folder(ctx, 3)
    owner = _applied_action(ctx, iso_after(20), "FIX-DSK-01", {"quarantine": str(old), "roots": []})
    report = run_maintenance(ctx)
    assert not old.exists() and young.exists()
    assert report.removed_quarantine == [old.name]
    assert ctx.actions.get(owner).state is ActionState.EXPIRED      # undo is no longer possible


def test_quarantine_of_undo_failed_fix_is_kept(ctx):
    old = _quarantine_folder(ctx, 40)
    owner = _applied_action(ctx, iso_after(20), "FIX-DSK-01", {"quarantine": str(old), "roots": []})
    ctx.actions.transition(owner, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED)
    run_maintenance(ctx)
    assert old.exists()


def test_retention_setting_is_respected(ctx):
    ctx.config = replace(ctx.config, remediation=replace(ctx.config.remediation, quarantine_retention_days=1))
    folder = _quarantine_folder(ctx, 2)
    run_maintenance(ctx)
    assert not folder.exists()


def test_quarantine_sweep_never_follows_links(ctx, tmp_path):
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    ctx.config.quarantine_dir.mkdir(parents=True, exist_ok=True)
    link = ctx.config.quarantine_dir / "20200101T000000-link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    run_maintenance(ctx)
    assert (outside / "keep.txt").read_text() == "keep"


def test_maintenance_is_skipped_when_log_is_read_only(ctx, monkeypatch):
    _applied_action(ctx, iso_before(1))
    monkeypatch.setattr(ctx.database, "is_writable", lambda: False)
    report = run_maintenance(ctx)
    assert report.expired_actions == [] and "read-only" in report.problems[0]


def test_old_scans_are_trimmed_at_start_up(ctx):
    ctx.config = replace(ctx.config, scan_retention_count=2)
    for _ in range(4):
        ctx.scans.save(make_scan())
    assert run_maintenance(ctx).removed_scans == 2 and ctx.scans.count() == 2


# -- FR-LOG-002 in scan output --------------------------------------------------------------

def test_scan_output_explains_a_hidden_fix(ctx, capsys, tmp_path):
    [first] = ctx.scans.save(make_scan([make_finding(target="Ethernet0")])).findings
    failing = FakeNetwork(adapters={"Ethernet0": AdapterState("Ethernet0", True, True, True, GUID)},
                          static_dns={GUID: ["8.8.4.4"]}, fail_on={"dns_auto"})
    invoker(ctx, tmp_path, ScriptedUI(True), failing).apply(first.finding_id)

    class Collector:
        from smart_pc_diag.common.models import Category
        category = Category.NETWORK

        async def collect(self):
            from smart_pc_diag.collection.models import CollectionResult
            return CollectionResult(self.category)

    class Diag:
        rules = type("R", (), {"errors": []})()

        def __init__(self, *_a):
            pass

        def diagnose(self, _results):
            return [make_finding(target="Ethernet0")]

    ctx.collectors_factory = lambda _config: {Collector.category: Collector()}
    from smart_pc_diag.application import scan_coordinator
    scan_coordinator.Diagnoser = Diag
    try:
        main(["scan", "--category", "network"], context=ctx)
    finally:
        from smart_pc_diag.diagnosis import Diagnoser
        scan_coordinator.Diagnoser = Diagnoser
    out = capsys.readouterr().out
    assert "FIX-NET-02 not offered: it failed on this item" in out and "--force" in out


# -- FR-LOG-005 purge -------------------------------------------------------------------------

def test_purge_deletes_only_old_entries_and_keeps_undo_failed(ctx):
    old_done = _applied_action(ctx, iso_after(10))
    old_broken = _applied_action(ctx, iso_after(10))
    ctx.actions.transition(old_broken, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED)
    time.sleep(1.1)                       # timestamps have one-second precision
    cutoff = utc_now_iso()
    time.sleep(1.1)
    recent = _applied_action(ctx, iso_after(10))

    actions, events = ctx.actions.purge_before(cutoff)
    remaining = {a.action_id for a in ctx.actions.history()}
    assert actions == 1 and events > 0
    assert old_done not in remaining and {old_broken, recent} <= remaining
    assert ctx.actions.get_snapshot(old_broken) is not None
    with pytest.raises(sqlite3.DatabaseError, match="FR-LOG-004"):     # guard is back on
        ctx.database.connection.execute("DELETE FROM audit_events")


def test_purge_from_cli_logs_itself(ctx, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    assert main(["purge", "--before", "2000-01-01"], context=ctx) == ExitCode.OK
    assert ctx.journal.recent(1)[0].event_type == "purge"
    assert "The purge itself was logged" in capsys.readouterr().out


def test_purge_needs_admin_and_confirmation(ctx, monkeypatch, capsys):
    ctx.actions.create(make_action())
    ctx.system = FakeSystemInfo(admin=False, user="alice")
    assert main(["purge", "--before", "2030-01-01"], context=ctx) == ExitCode.FAILED
    ctx.system = FakeSystemInfo(admin=True, user="alice")
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert main(["purge", "--before", "2030-01-01"], context=ctx) == ExitCode.OK
    assert len(ctx.actions.history()) == 1 and "Nothing was deleted" in capsys.readouterr().out


def test_purge_rolls_back_completely_on_error(ctx, monkeypatch):
    ctx.actions.create(make_action())
    ctx.database.connection.execute("UPDATE action_records SET created_at = ?", (iso_before(400),))
    real_execute = ctx.database.connection.execute

    class Boom:
        """Passes everything to the real connection except the final DELETE."""

        def __init__(self, conn):
            self.conn = conn

        def __getattr__(self, name):
            return getattr(self.conn, name)

        def execute(self, sql, *args):
            if sql.startswith("DELETE FROM action_records"):
                raise sqlite3.OperationalError("disk I/O error")
            return self.conn.execute(sql, *args)

    monkeypatch.setattr(ctx.database, "_conn", Boom(ctx.database.connection))
    with pytest.raises(sqlite3.OperationalError):
        ctx.actions.purge_before(iso_before(1))
    monkeypatch.undo()
    assert real_execute("SELECT enabled FROM purge_guard").fetchone()[0] == 0
    assert len(ctx.actions.history()) == 1
