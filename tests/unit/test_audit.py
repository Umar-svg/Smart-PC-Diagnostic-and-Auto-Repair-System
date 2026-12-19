"""Logging layer: WAL, transactions, append-only journal, repositories."""
import sqlite3

import pytest

from smart_pc_diag.audit import ActionRepository, AuditJournal, Database, EventType, ScanRepository
from smart_pc_diag.common.errors import AuditLogUnavailable, NotFoundError, ValidationError
from smart_pc_diag.common.models import (
    ActionState, Category, Outcome, Severity, Snapshot,
)
from smart_pc_diag.common.timeutil import iso_after, iso_before, utc_now_iso
from tests.unit.conftest import make_action, make_finding, make_scan


@pytest.fixture
def db():
    database = Database(":memory:")
    yield database
    database.close()


@pytest.fixture
def actions(db):
    return ActionRepository(db, AuditJournal(db))


# -- database ------------------------------------------------------------------

def test_file_database_uses_wal_and_passes_integrity(tmp_path):
    with Database(tmp_path / "audit.db") as database:
        assert database.journal_mode == "wal"
        assert database.integrity_ok()
        assert database.is_writable()


def test_unopenable_path_raises_audit_unavailable(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(AuditLogUnavailable):
        Database(blocker / "audit.db")  # parent is a file, not a folder


def test_transaction_rolls_back_everything_on_error(db):
    journal = AuditJournal(db)
    with pytest.raises(RuntimeError):
        with db.transaction():
            journal.record(EventType.UNDO, windows_user="a", elevated=False)
            raise RuntimeError("boom")
    assert journal.recent() == []


def test_read_only_database_is_reported_not_writable(tmp_path):
    path = tmp_path / "audit.db"
    Database(path).close()
    readonly = Database.__new__(Database)  # open the same file read-only
    readonly.path, readonly._depth = str(path), 0
    readonly._conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None)
    assert readonly.is_writable() is False
    readonly.close()


# -- append-only journal (FR-LOG-004) -------------------------------------------

def test_audit_events_cannot_be_edited_or_deleted(db):
    journal = AuditJournal(db)
    journal.record(EventType.SCAN_STARTED, windows_user="alice", elevated=False)
    with pytest.raises(sqlite3.DatabaseError, match="FR-LOG-004"):
        db.connection.execute("UPDATE audit_events SET outcome = 'forged'")
    with pytest.raises(sqlite3.DatabaseError, match="FR-LOG-004"):
        db.connection.execute("DELETE FROM audit_events")
    assert len(journal.recent()) == 1


def test_journal_has_no_edit_or_delete_methods():
    public = {name for name in dir(AuditJournal) if not name.startswith("_")}
    assert not {n for n in public if "update" in n or "delete" in n or "edit" in n}


# -- scans ---------------------------------------------------------------------

def test_scan_round_trip_assigns_ids(db):
    repo = ScanRepository(db)
    scan = repo.save(make_scan([make_finding(), make_finding(fix_id=None, severity=Severity.CRITICAL)]))
    assert scan.scan_id == "S-0001"
    assert [f.finding_id for f in scan.findings] == ["F-0001", "F-0002"]
    loaded = repo.get("S-0001")
    assert loaded.findings[1].report_only and loaded.findings[1].severity is Severity.CRITICAL
    assert loaded.findings[0].evidence[0].detail == "timeout after 3 s"
    assert repo.get_finding("F-0002").title == scan.findings[1].title
    assert repo.latest().scan_id == "S-0001"


def test_finding_without_evidence_is_refused(db):
    with pytest.raises(ValidationError):
        ScanRepository(db).save(make_scan([make_finding(evidence=[])]))


def test_unknown_finding(db):
    with pytest.raises(NotFoundError):
        ScanRepository(db).get_finding("F-0999")


def test_retention_keeps_latest_scans_and_action_records(db, actions):
    repo = ScanRepository(db)
    for _ in range(5):
        repo.save(make_scan())
    actions.create(make_action(finding_id="F-0001"))
    assert repo.enforce_retention(keep_latest=2) == 3
    assert repo.count() == 2
    assert repo.latest().scan_id == "S-0005"
    assert actions.get("A-0001").finding_id == "F-0001"  # action record survives
    with pytest.raises(NotFoundError):
        repo.get_finding("F-0001")


# -- actions -------------------------------------------------------------------

def test_create_and_transition_records_audit_events(db, actions):
    record = actions.create(make_action())
    assert record.action_id == "A-0001" and record.state is ActionState.PROPOSED
    actions.transition("A-0001", ActionState.CONFIRMED)
    done = actions.transition("A-0001", ActionState.SNAPSHOT_SAVED)
    assert done.state is ActionState.SNAPSHOT_SAVED
    events = AuditJournal(db).events_for_action(1)
    assert [e.event_type for e in events] == ["fix proposed", "state change", "state change"]


def test_illegal_transition_changes_nothing(db, actions):
    actions.create(make_action())
    with pytest.raises(ValidationError):
        actions.transition("A-0001", ActionState.APPLIED)
    assert actions.get("A-0001").state is ActionState.PROPOSED
    assert len(AuditJournal(db).events_for_action(1)) == 1


def test_new_action_must_start_proposed(actions):
    with pytest.raises(ValidationError):
        actions.create(make_action(state=ActionState.APPLIED))


def _drive_to(actions, action_id, outcome_state, outcome):
    for state in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED, ActionState.APPLYING,
                  ActionState.VERIFYING):
        actions.transition(action_id, state)
    actions.transition(action_id, outcome_state, outcome)


def test_history_filters(actions):
    actions.create(make_action())
    actions.create(make_action(fix_id="FIX-DSK-01", category=Category.DISK, target="C:"))
    _drive_to(actions, "A-0001", ActionState.ROLLED_BACK, Outcome.ROLLED_BACK)
    assert [r.action_id for r in actions.history()] == ["A-0002", "A-0001"]
    assert [r.action_id for r in actions.history(category=Category.DISK)] == ["A-0002"]
    assert [r.action_id for r in actions.history(outcomes=Outcome.filter_group("failed"))] == ["A-0001"]
    assert actions.history(since=iso_after(1)) == []
    assert len(actions.history(until=iso_after(1))) == 2


def test_failed_since_finds_only_same_fix_and_target(actions):
    actions.create(make_action())
    actions.create(make_action(target="Wi-Fi"))
    _drive_to(actions, "A-0001", ActionState.ROLLED_BACK, Outcome.ROLLED_BACK)
    _drive_to(actions, "A-0002", ActionState.ROLLED_BACK, Outcome.ROLLED_BACK)
    hits = actions.failed_since("FIX-NET-02", "Ethernet0", iso_before(30))
    assert [r.action_id for r in hits] == ["A-0001"]


def test_unfinished_actions_are_found(actions):
    actions.create(make_action())
    actions.create(make_action())
    actions.transition("A-0002", ActionState.CONFIRMED)
    actions.transition("A-0002", ActionState.SNAPSHOT_SAVED)
    actions.transition("A-0002", ActionState.APPLYING)
    assert [r.action_id for r in actions.unfinished()] == ["A-0002"]


def test_snapshot_round_trip(actions):
    actions.create(make_action())
    saved = actions.save_snapshot(Snapshot("A-0001", {"dns": ["10.0.0.1"]},
                                           utc_now_iso(), iso_after(30)))
    assert saved.snapshot_id == 1
    assert actions.get_snapshot("A-0001").prior_state == {"dns": ["10.0.0.1"]}
    assert actions.get_snapshot("A-0009") is None


def test_snapshot_for_missing_action_and_unserialisable_data(actions):
    with pytest.raises(NotFoundError):
        actions.save_snapshot(Snapshot("A-0042", {}, utc_now_iso(), iso_after(30)))
    actions.create(make_action())
    with pytest.raises(ValidationError):
        actions.save_snapshot(Snapshot("A-0001", {"bad": object()}, utc_now_iso(), iso_after(30)))


def test_action_records_cannot_be_deleted(db, actions):
    actions.create(make_action())
    with pytest.raises(sqlite3.DatabaseError, match="FR-LOG-004"):
        db.connection.execute("DELETE FROM action_records")


# -- schema migration v1 -> v2 (Phase 3 added findings.kind and findings.details) ----

def test_version_1_database_is_upgraded_and_keeps_old_data(tmp_path):
    path = tmp_path / "audit.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE scans (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
            finished_at TEXT, categories TEXT NOT NULL, status TEXT NOT NULL,
            category_results TEXT NOT NULL DEFAULT '[]', windows_user TEXT NOT NULL,
            elevated INTEGER NOT NULL);
        CREATE TABLE findings (id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id INTEGER NOT NULL,
            category TEXT NOT NULL, severity TEXT NOT NULL, title TEXT NOT NULL,
            explanation TEXT NOT NULL, target TEXT NOT NULL, fix_id TEXT, rule_id TEXT);
        INSERT INTO scans VALUES (1, '2026-12-09T17:00:00+00:00', NULL, '["disk"]', 'completed', '[]', 'u', 0);
        INSERT INTO findings VALUES (1, 1, 'disk', 'Warning', 'Old finding', 'x.', 'C:', NULL, NULL);
        PRAGMA user_version = 1;
    """)
    old.close()

    with Database(path) as database:
        assert database.connection.execute("PRAGMA user_version").fetchone()[0] == 2
        repo = ScanRepository(database)
        legacy = repo.get_finding("F-0001")
        assert legacy.title == "Old finding" and legacy.kind == "" and legacy.details == {}
        saved = repo.save(make_scan([make_finding(kind="network.dns_failure", details={"server": "1.1.1.1"})]))
        again = repo.get_finding(saved.findings[0].finding_id)
        assert again.kind == "network.dns_failure" and again.details == {"server": "1.1.1.1"}


def test_history_query_over_10000_entries_is_under_one_second(db):
    """NFR-PER-004 (unit-level; the VM measurement is in tests/vm)."""
    import time as _time
    rows = [(f"F-{i:04d}", "FIX-NET-02", f"Ethernet{i % 7}", ["network", "disk", "drivers"][i % 3],
             "applied", ["success", "rolled back", "undone"][(i // 3) % 3], "", "alice", 1,
             f"2026-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}T10:00:00+00:00", "2026-12-01T10:00:00+00:00")
            for i in range(10_000)]
    with db.transaction() as conn:
        conn.executemany(
            "INSERT INTO action_records (finding_ref, fix_id, target, category, state, outcome, message,"
            " windows_user, elevated, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    actions = ActionRepository(db, AuditJournal(db))
    started = _time.perf_counter()
    found = actions.history(category=Category.NETWORK, since="2026-03-01T00:00:00+00:00",
                            until="2026-09-30T23:59:59+00:00", outcomes=Outcome.filter_group("failed"))
    assert _time.perf_counter() - started < 1.0
    assert found and all(r.category is Category.NETWORK for r in found)
