"""FIX-DSK-01: move old temporary files into quarantine (FR-REM-009, NFR-SEC-003).

Safety rules built into this fix:
* Files are **moved**, never deleted. Undo moves them back.
* Only folders listed in the configuration are touched, and only files that
  really sit inside them: symbolic links and junctions are skipped, so a link
  inside %TEMP% can never lead the fix into Documents.
* Files changed in the last 24 hours are left alone; programs that are
  running may still need them.
* File *contents* are never opened, only moved.
* A file that is in use (locked) is simply skipped.

Quarantine layout: ``<data>\\quarantine\\<token>\\<n>\\<path relative to temp folder n>``.
The layout itself records where each file came from, so undo works even if
the program crashed half-way through the move.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import time
from collections.abc import Iterator
from pathlib import Path

from ...common.errors import WindowsApiError
from ...common.models import Finding
from ...common.paths import drive_of, expand_folders
from ...common.timeutil import utc_now_iso
from ..base import (
    FixCommand, FixNotApplicableError, FixPreview, PlannedChange, Snapshot, VerifyResult,
)
from ..registry import register

MIN_FILE_AGE_HOURS = 24
_REPARSE_POINT = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks, cloud placeholders)
MB = 1024 ** 2


def _is_link(path: str, info: os.stat_result | None = None) -> bool:
    info = info or os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:   # different drives
        return False


def candidate_files(root: str, min_age_seconds: float, exclude: str,
                    now: float | None = None) -> Iterator[tuple[str, int]]:
    """Yield (path, size) of regular files under ``root`` that are old enough to move."""
    cutoff = (now or time.time()) - min_age_seconds
    for folder, dirnames, filenames in os.walk(root, onerror=lambda _e: None, followlinks=False):
        # Do not descend into links/junctions or into the quarantine itself.
        kept = []
        for name in dirnames:
            full = os.path.join(folder, name)
            try:
                if _is_link(full) or _inside(full, exclude):
                    continue
            except OSError:
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            full = os.path.join(folder, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if _is_link(full, info) or not stat.S_ISREG(info.st_mode):
                continue
            if info.st_mtime > cutoff or not _inside(full, root):
                continue
            yield full, info.st_size


def _move(source: str, destination: str) -> None:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if drive_of(source) == drive_of(destination):
        os.replace(source, destination)       # same volume: a rename, nothing copied
    else:
        shutil.move(source, destination)


@register
class QuarantineTempFiles(FixCommand):
    fix_id = "FIX-DSK-01"

    def _roots(self, finding: Finding) -> list[str]:
        drive = str(finding.details.get("drive") or finding.target or "")
        roots = [r for r in expand_folders(self.context.config.remediation.temp_folders)
                 if drive_of(r) == drive.upper()]
        if not roots:
            raise FixNotApplicableError(f"No configured temp folder is on drive {drive or '?'}.")
        return roots

    def _plan(self, finding: Finding) -> tuple[list[str], dict[str, tuple[int, int]]]:
        roots = self._roots(finding)
        exclude = str(self.context.quarantine_dir)
        summary = {}
        for root in roots:
            files = list(candidate_files(root, MIN_FILE_AGE_HOURS * 3600, exclude))
            summary[root] = (len(files), sum(size for _p, size in files))
        if not any(count for count, _b in summary.values()):
            raise FixNotApplicableError("No temporary files older than 24 hours were found to move.")
        return roots, summary

    def preview(self, finding: Finding) -> FixPreview:
        _roots, summary = self._plan(finding)
        changes = [PlannedChange(root, f"{count} file(s), {size / MB:.1f} MB",
                                 "moved to quarantine") for root, (count, size) in summary.items()]
        days = self.context.config.remediation.quarantine_retention_days
        return FixPreview(changes, notes=[
            f"Quarantine folder: {self.context.quarantine_dir}",
            f"Nothing is deleted now; quarantined files are kept for {days} days "
            "and can be moved back with undo.",
            f"Files changed in the last {MIN_FILE_AGE_HOURS} hours and files in use are left alone.",
        ])

    def snapshot(self, finding: Finding) -> Snapshot:
        roots, summary = self._plan(finding)
        token = f"{utc_now_iso()[:19].replace(':', '').replace('-', '')}-{secrets.token_hex(4)}"
        return {"token": token, "quarantine": str(self.context.quarantine_dir / token),
                "roots": roots, "planned_files": sum(c for c, _b in summary.values()),
                "planned_bytes": sum(b for _c, b in summary.values())}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        quarantine = Path(snapshot["quarantine"])
        moved, skipped = [], 0
        for index, root in enumerate(snapshot["roots"]):
            for path, size in candidate_files(root, MIN_FILE_AGE_HOURS * 3600,
                                              str(self.context.quarantine_dir)):
                target = quarantine / str(index) / os.path.relpath(path, root)
                try:
                    _move(path, str(target))
                except OSError:
                    skipped += 1        # in use or access denied: leave it where it is
                    continue
                moved.append({"original": path, "quarantined": str(target), "size": size})
        quarantine.mkdir(parents=True, exist_ok=True)
        (quarantine / "manifest.json").write_text(json.dumps(
            {"roots": snapshot["roots"], "moved": moved, "skipped": skipped}, indent=1), encoding="utf-8")

    def _quarantined(self, snapshot: Snapshot) -> Iterator[tuple[str, str]]:
        """(quarantined path, original path) for every file still in quarantine."""
        quarantine = Path(snapshot["quarantine"])
        for index, root in enumerate(snapshot["roots"]):
            base = quarantine / str(index)
            for folder, _dirs, files in os.walk(base):
                for name in files:
                    held = os.path.join(folder, name)
                    yield held, os.path.join(root, os.path.relpath(held, base))

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        held = list(self._quarantined(snapshot))
        if not held:
            return VerifyResult(False, "no file could be moved (all were in use)")
        still_there = [original for _h, original in held if os.path.exists(original)]
        if still_there:
            return VerifyResult(False, f"{len(still_there)} file(s) exist in both places")
        return VerifyResult(True, f"{len(held)} file(s) moved to quarantine")

    def undo(self, snapshot: Snapshot) -> None:
        failures = []
        for held, original in self._quarantined(snapshot):
            if os.path.exists(original):
                continue           # a newer file has the same name: keep ours in quarantine
            try:
                _move(held, original)
            except OSError as exc:
                failures.append(f"{original}: {exc.strerror or exc}")
        if failures:
            raise WindowsApiError(f"{len(failures)} file(s) could not be moved back, e.g. {failures[0]}")

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        left = list(self._quarantined(snapshot))
        missing = [original for _h, original in left if not os.path.exists(original)]
        if missing:
            return VerifyResult(False, f"{len(missing)} file(s) are still only in quarantine")
        if left:
            return VerifyResult(True, f"all files restored; {len(left)} kept in quarantine because a "
                                      "newer file with the same name now exists")
        return VerifyResult(True, "all files moved back")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        return [f"Open {snapshot.get('quarantine')} in File Explorer.",
                "Each numbered folder matches one temp folder, in this order: "
                + "; ".join(f"{i} = {r}" for i, r in enumerate(snapshot.get("roots", []))) + ".",
                "Move the files from each numbered folder back into its temp folder."]
