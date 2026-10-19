"""SQLite journal of every fix that was attempted.

The snapshot stored here is what makes undo possible later, even after the
program has been closed and reopened.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .fix import Finding

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fix_id        TEXT NOT NULL,
    finding_id    TEXT NOT NULL,
    finding_json  TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    status        TEXT NOT NULL,
    message       TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
)
"""


class Journal:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.row_factory = sqlite3.Row
        self._db.execute(_SCHEMA)
        self._db.commit()

    def open_entry(self, fix_id: str, finding: Finding, snapshot: dict[str, Any]) -> int:
        now = time.time()
        cur = self._db.execute(
            "INSERT INTO entries (fix_id, finding_id, finding_json, snapshot_json,"
            " status, created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
            (fix_id, finding.id, json.dumps(finding.to_dict()), json.dumps(snapshot), now, now),
        )
        self._db.commit()
        return int(cur.lastrowid)

    def set_status(self, entry_id: int, status: str, message: str = "") -> None:
        self._db.execute(
            "UPDATE entries SET status = ?, message = ?, updated_at = ? WHERE id = ?",
            (status, message, time.time(), entry_id),
        )
        self._db.commit()

    def get(self, entry_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return self._parse(row) if row else None

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT * FROM entries ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._parse(r) for r in rows]

    @staticmethod
    def _parse(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["finding"] = Finding.from_dict(json.loads(d.pop("finding_json")))
        d["snapshot"] = json.loads(d.pop("snapshot_json"))
        return d
