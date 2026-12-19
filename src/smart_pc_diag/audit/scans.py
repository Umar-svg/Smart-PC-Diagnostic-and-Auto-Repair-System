"""Storing and reading scans, findings and evidence (Table 28)."""
from __future__ import annotations

import json

from ..common.errors import NotFoundError, ValidationError
from ..common.models import (
    Category, CategoryResult, Evidence, Finding, Scan, ScanStatus, Severity,
    format_finding_id, format_scan_id, parse_finding_id, parse_scan_id,
)
from .database import Database


def _details_json(finding: Finding) -> str:
    try:
        return json.dumps(finding.details, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Details of finding '{finding.title}' are not JSON: {exc}") from exc


class ScanRepository:
    """Saves whole scans in one transaction and reads them back."""

    def __init__(self, database: Database) -> None:
        self._db = database

    # -- writing ---------------------------------------------------------------

    def save(self, scan: Scan) -> Scan:
        """Insert a finished scan with all its findings and evidence.

        IDs are filled in on the objects passed in. Either everything is
        stored or nothing is.
        """
        if scan.scan_id is not None:
            raise ValidationError(f"Scan {scan.scan_id} has already been saved.")
        for finding in scan.findings:
            if not finding.evidence:  # Table 28: at least one per finding
                raise ValidationError(f"Finding '{finding.title}' has no evidence.")

        with self._db.transaction() as conn:
            scan_number = conn.execute(
                "INSERT INTO scans (started_at, finished_at, categories, status,"
                " category_results, windows_user, elevated) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (scan.started_at, scan.finished_at,
                 json.dumps([c.value for c in scan.categories]), scan.status.value,
                 json.dumps([{"category": r.category.value, "complete": r.complete,
                              "reason": r.reason} for r in scan.category_results]),
                 scan.windows_user, int(scan.elevated)),
            ).lastrowid
            scan.scan_id = format_scan_id(int(scan_number))

            for finding in scan.findings:
                finding_number = conn.execute(
                    "INSERT INTO findings (scan_id, category, severity, title, explanation,"
                    " target, fix_id, rule_id, kind, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scan_number, finding.category.value, finding.severity.value,
                     finding.title, finding.explanation, finding.target,
                     finding.fix_id, finding.rule_id, finding.kind, _details_json(finding)),
                ).lastrowid
                finding.finding_id = format_finding_id(int(finding_number))
                finding.scan_id = scan.scan_id
                for item in finding.evidence:
                    item.evidence_id = int(conn.execute(
                        "INSERT INTO evidence (finding_id, source, observed_at, detail)"
                        " VALUES (?, ?, ?, ?)",
                        (finding_number, item.source, item.observed_at, item.detail),
                    ).lastrowid)
        return scan

    def enforce_retention(self, keep_latest: int) -> int:
        """Delete all but the newest ``keep_latest`` scans (Table 30).

        Findings and evidence go with them (ON DELETE CASCADE); action
        records are kept. Returns how many scans were removed.
        """
        if keep_latest < 1:
            raise ValidationError("At least one scan must be kept.")
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM scans WHERE id NOT IN"
                " (SELECT id FROM scans ORDER BY id DESC LIMIT ?)", (keep_latest,)
            )
            return cursor.rowcount

    # -- reading ---------------------------------------------------------------

    def get(self, scan_id: str) -> Scan:
        row = self._db.connection.execute(
            "SELECT * FROM scans WHERE id = ?", (parse_scan_id(scan_id),)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"There is no scan {scan_id}.")
        return self._build_scan(row)

    def latest(self) -> Scan | None:
        row = self._db.connection.execute(
            "SELECT * FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return self._build_scan(row) if row else None

    def get_finding(self, finding_id: str) -> Finding:
        row = self._db.connection.execute(
            "SELECT * FROM findings WHERE id = ?", (parse_finding_id(finding_id),)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"There is no finding {finding_id}. Run a scan first.")
        return self._build_finding(row)

    def summaries(self, limit: int = 50) -> list[dict]:
        """Newest scans first, with finding counts per severity (for history lists)."""
        rows = self._db.connection.execute(
            "SELECT s.*, "
            "(SELECT COUNT(*) FROM findings f WHERE f.scan_id = s.id) AS total, "
            "(SELECT COUNT(*) FROM findings f "
            " WHERE f.scan_id = s.id AND f.severity = 'Critical') AS critical, "
            "(SELECT COUNT(*) FROM findings f WHERE f.scan_id = s.id AND f.severity = 'Warning') AS warning, "
            "(SELECT COUNT(*) FROM findings f WHERE f.scan_id = s.id AND f.severity = 'Info') AS info "
            "FROM scans s ORDER BY s.id DESC LIMIT ?", (limit,)).fetchall()
        return [{
            "scan_id": format_scan_id(r["id"]), "started_at": r["started_at"],
            "finished_at": r["finished_at"], "categories": json.loads(r["categories"]),
            "status": r["status"], "findings": r["total"], "critical": r["critical"],
            "warning": r["warning"], "info": r["info"], "windows_user": r["windows_user"],
            "elevated": bool(r["elevated"]),
        } for r in rows]

    def count(self) -> int:
        return int(self._db.connection.execute("SELECT COUNT(*) FROM scans").fetchone()[0])

    # -- row -> object -----------------------------------------------------------

    def _build_scan(self, row) -> Scan:
        finding_rows = self._db.connection.execute(
            "SELECT * FROM findings WHERE scan_id = ? ORDER BY id", (row["id"],)
        ).fetchall()
        return Scan(
            scan_id=format_scan_id(row["id"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            categories=[Category(c) for c in json.loads(row["categories"])],
            status=ScanStatus(row["status"]),
            category_results=[
                CategoryResult(Category(r["category"]), bool(r["complete"]), r.get("reason", ""))
                for r in json.loads(row["category_results"])
            ],
            windows_user=row["windows_user"],
            elevated=bool(row["elevated"]),
            findings=[self._build_finding(f) for f in finding_rows],
        )

    def _build_finding(self, row) -> Finding:
        evidence_rows = self._db.connection.execute(
            "SELECT * FROM evidence WHERE finding_id = ? ORDER BY id", (row["id"],)
        ).fetchall()
        return Finding(
            finding_id=format_finding_id(row["id"]),
            scan_id=format_scan_id(row["scan_id"]),
            category=Category(row["category"]),
            severity=Severity(row["severity"]),
            title=row["title"],
            explanation=row["explanation"],
            target=row["target"],
            fix_id=row["fix_id"],
            rule_id=row["rule_id"],
            kind=row["kind"],
            details=json.loads(row["details"] or "{}"),
            evidence=[Evidence(e["source"], e["observed_at"], e["detail"], e["id"])
                      for e in evidence_rows],
        )
