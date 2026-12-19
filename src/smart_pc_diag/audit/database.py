"""SQLite connection, schema and transactions for the audit log.

Design notes (for the project defence):

* **One local file** (CON-04). Path comes from the configuration.
* **WAL mode** (NFR-REL-003). Write-ahead logging keeps the database
  consistent if the PC loses power in the middle of a write.
* **Explicit transactions.** ``Database.transaction()`` wraps a group of
  writes so they all succeed or none do. It can be nested; only the
  outermost block commits.
* **Append-only audit journal** (FR-LOG-004). Triggers inside the database
  reject every UPDATE of ``audit_events`` and every DELETE unless the
  administrator purge (FR-LOG-005) has switched the guard on. So even a bug
  in our own code cannot rewrite history.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..common.errors import AuditLogUnavailable

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    categories       TEXT NOT NULL,            -- JSON list of category names
    status           TEXT NOT NULL CHECK (status IN ('completed', 'cancelled', 'incomplete')),
    category_results TEXT NOT NULL DEFAULT '[]',
    windows_user     TEXT NOT NULL,
    elevated         INTEGER NOT NULL CHECK (elevated IN (0, 1))
);

CREATE TABLE IF NOT EXISTS findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id     INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    category    TEXT NOT NULL,
    severity    TEXT NOT NULL CHECK (severity IN ('Info', 'Warning', 'Critical')),
    title       TEXT NOT NULL,
    explanation TEXT NOT NULL,
    target      TEXT NOT NULL,
    fix_id      TEXT,
    rule_id     TEXT,
    kind        TEXT NOT NULL DEFAULT '',
    details     TEXT NOT NULL DEFAULT '{}'      -- JSON parameters for the fix
);
CREATE INDEX IF NOT EXISTS ix_findings_scan ON findings(scan_id);

CREATE TABLE IF NOT EXISTS evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id  INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    source      TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    detail      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evidence_finding ON evidence(finding_id);

-- Action records keep a text copy of the finding ID instead of a foreign
-- key, because old scans are removed after 50 scans (Table 30) but their
-- action records must stay.
CREATE TABLE IF NOT EXISTS action_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_ref  TEXT,
    fix_id       TEXT NOT NULL,
    target       TEXT NOT NULL,
    category     TEXT NOT NULL,
    state        TEXT NOT NULL,
    outcome      TEXT NOT NULL,
    message      TEXT NOT NULL DEFAULT '',
    windows_user TEXT NOT NULL,
    elevated     INTEGER NOT NULL CHECK (elevated IN (0, 1)),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_actions_lookup ON action_records(fix_id, target, created_at);
CREATE INDEX IF NOT EXISTS ix_actions_state ON action_records(state);

CREATE TABLE IF NOT EXISTS snapshots (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id        INTEGER NOT NULL UNIQUE REFERENCES action_records(id),
    prior_state      TEXT NOT NULL,             -- JSON
    restore_point_id INTEGER,
    created_at       TEXT NOT NULL,
    expires_at       TEXT NOT NULL
);

-- The audit journal: one row per thing that happened. Never edited.
CREATE TABLE IF NOT EXISTS audit_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at  TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    scan_id      INTEGER,
    action_id    INTEGER,
    fix_id       TEXT,
    target       TEXT,
    windows_user TEXT NOT NULL,
    elevated     INTEGER NOT NULL CHECK (elevated IN (0, 1)),
    outcome      TEXT NOT NULL DEFAULT '',
    detail       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_events_time ON audit_events(occurred_at);

-- Single-row switch that only the purge operation turns on (FR-LOG-005).
CREATE TABLE IF NOT EXISTS purge_guard (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
);
INSERT OR IGNORE INTO purge_guard (id, enabled) VALUES (1, 0);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'Audit entries cannot be edited (FR-LOG-004).');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
WHEN (SELECT enabled FROM purge_guard WHERE id = 1) = 0
BEGIN
    SELECT RAISE(ABORT, 'Audit entries cannot be deleted one by one (FR-LOG-004).');
END;

CREATE TRIGGER IF NOT EXISTS action_records_no_delete
BEFORE DELETE ON action_records
WHEN (SELECT enabled FROM purge_guard WHERE id = 1) = 0
BEGIN
    SELECT RAISE(ABORT, 'Action records cannot be deleted one by one (FR-LOG-004).');
END;
"""


class Database:
    """A connection to the audit database with schema set up and WAL enabled.

    Use ``":memory:"`` as the path in unit tests.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._depth = 0  # nesting level of transaction()
        try:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            # isolation_level=None: we manage BEGIN/COMMIT ourselves.
            self._conn = sqlite3.connect(self.path, isolation_level=None, timeout=5.0)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if self.path != ":memory:":
                mode = self._conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                if str(mode).lower() != "wal":
                    raise AuditLogUnavailable(f"SQLite refused WAL mode (got '{mode}').")
                self._conn.execute("PRAGMA synchronous = FULL")
            self._create_schema()
        except (sqlite3.Error, OSError) as exc:
            raise AuditLogUnavailable(f"Cannot open the audit log at {self.path}: {exc}") from exc

    # -- set-up ------------------------------------------------------------

    def _create_schema(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise AuditLogUnavailable(
                f"The audit log was created by a newer version of this tool "
                f"(schema {version}, this version understands {SCHEMA_VERSION})."
            )
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _migrate(self) -> None:
        """Bring a database made by an older version up to date.

        Version 1 (Phase 1/2) had no ``kind`` and ``details`` columns on
        ``findings``. ``CREATE TABLE IF NOT EXISTS`` does not add columns to an
        existing table, so they are added here. Existing rows keep working.
        """
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(findings)")}
        if "kind" not in columns:
            self._conn.execute("ALTER TABLE findings ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
        if "details" not in columns:
            self._conn.execute("ALTER TABLE findings ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")

    # -- public API ----------------------------------------------------------

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    @property
    def journal_mode(self) -> str:
        return str(self._conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a block of writes atomically.

        ``BEGIN IMMEDIATE`` takes the write lock at the start, so two copies
        of the program cannot interleave their writes.
        """
        outermost = self._depth == 0
        try:
            if outermost:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._conn
            finally:
                self._depth -= 1
            if outermost:
                self._conn.execute("COMMIT")
        except BaseException:
            if outermost and self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    def is_writable(self) -> bool:
        """True when a write lock can be taken right now (FR-ERR-004)."""
        if self._depth > 0:
            return True
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                # A real (no-op) write: a read-only file fails here, not at BEGIN.
                self._conn.execute("UPDATE purge_guard SET enabled = enabled WHERE id = 1")
            finally:
                self._conn.execute("ROLLBACK")
            return True
        except sqlite3.Error:
            return False

    def integrity_ok(self) -> bool:
        """Run SQLite's own consistency check (used by NFR-REL-003 tests)."""
        return self._conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
