"""Command line entry point: pcdoctor scan | fix | history | undo."""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path

from .core.engine import Engine
from .core.journal import Journal
from .modules import FIXES, SCANNERS


def journal_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "pcdoctor" / "journal.db"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except AttributeError:
        return False


def collect_findings():
    findings = []
    for scanner in SCANNERS:
        findings.extend(scanner())
    return findings


def cmd_scan(_args, _engine) -> int:
    findings = collect_findings()
    if not findings:
        print("No problems found.")
        return 0
    for f in findings:
        fixable = "auto-fix available" if f.fix_id else "report only"
        print(f"[{f.severity.value.upper()}] {f.id}: {f.title} ({fixable})\n    {f.detail}")
    return 0


def cmd_fix(args, engine: Engine) -> int:
    if not args.dry_run and not is_admin():
        print("Run this from an elevated (administrator) terminal.")
        return 1
    matches = [f for f in collect_findings() if f.id == args.finding_id]
    if not matches:
        print(f"No current finding with id '{args.finding_id}'. Run 'pcdoctor scan' first.")
        return 1
    result = engine.run_fix(matches[0], dry_run=args.dry_run)
    print(f"{result.status}: {result.message}")
    if result.entry_id:
        print(f"Journal entry {result.entry_id}. Undo with: pcdoctor undo {result.entry_id}")
    return 0 if result.status in ("applied", "dry_run") else 1


def cmd_history(_args, engine: Engine) -> int:
    for e in engine.journal.history():
        print(f"#{e['id']:<3} {e['status']:<12} {e['fix_id']:<22} {e['message']}")
    return 0


def cmd_undo(args, engine: Engine) -> int:
    if not is_admin():
        print("Run this from an elevated (administrator) terminal.")
        return 1
    result = engine.undo(args.entry_id)
    print(f"{result.status}: {result.message}")
    return 0 if result.status == "undone" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pcdoctor", description="Smart PC Diagnostic and Auto Repair System")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan", help="look for problems, change nothing")
    p_fix = sub.add_parser("fix", help="repair one finding")
    p_fix.add_argument("finding_id")
    p_fix.add_argument("--dry-run", action="store_true")
    sub.add_parser("history", help="show every fix that was applied")
    p_undo = sub.add_parser("undo", help="reverse a fix from the journal")
    p_undo.add_argument("entry_id", type=int)

    args = parser.parse_args(argv)
    engine = Engine(Journal(journal_path()), {f.fix_id: f for f in FIXES})
    handlers = {"scan": cmd_scan, "fix": cmd_fix, "history": cmd_history, "undo": cmd_undo}
    return handlers[args.cmd](args, engine)


if __name__ == "__main__":
    sys.exit(main())
