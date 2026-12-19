"""Command-line interface: ``python -m smart_pc_diag <command>`` (FR-UI-001).

The CLI only parses arguments, calls the application layer and prints
results. It contains no business rules, so the GUI and local API can reuse
the same application code and behave identically.

Exit codes (FR-UI-005):
    0  no Warning or Critical findings
    1  Warning or Critical findings exist
    2  the command itself failed
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from collections.abc import Callable, Sequence
from enum import IntEnum

from .. import __version__
from ..application.context import AppContext, build_context, first_run_notice
from ..application.collector_factory import build_default_collectors
from ..application.fix_invoker import FixInvoker, FixOutcome, build_invoker
from ..application.history_service import HistoryFilter, list_history, recent_failure
from ..application.startup import start_up as run_start_up
from ..application.operation_lock import OperationLock
from ..application.report_service import build_report
from ..application.scan_coordinator import ProgressEvent, ScanCoordinator, create_scan_coordinator
from ..audit import EventType
from ..common.catalogue import fix_info
from ..common.errors import AuditLogUnavailable, SmartPcDiagError
from ..common.models import (
    ActionRecord, Category, Finding, Severity, format_action_id, format_finding_id, format_scan_id,
    parse_action_id, parse_finding_id, parse_scan_id,
)
from ..common.timeutil import parse_user_date, to_local_display
from ..config import AppConfig, load_config
from ..diagnosis import Diagnoser
from ..knowledge.scraper import ScrapeError, update_cache
from .api_server import ApiServer
from .reports import render_html, render_json, write_atomically
from ..windows import WindowsSystemInfo

log = logging.getLogger(__name__)


class ExitCode(IntEnum):
    OK = 0
    FINDINGS = 1
    FAILED = 2


# --------------------------------------------------------------------------
# Argument parser
# --------------------------------------------------------------------------

def _category_list(text: str) -> list[Category]:
    """argparse type for ``--category network,disk``."""
    try:
        return Category.parse_list(text)
    except SmartPcDiagError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _argument(convert: Callable[[str], str]) -> Callable[[str], str]:
    """Wrap a converter so argparse prints our message on bad input."""
    def check(text: str) -> str:
        try:
            return convert(text)
        except SmartPcDiagError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc
    return check


def _finding_id(text: str) -> str:
    return format_finding_id(parse_finding_id(text))   # "f-0007" -> "F-0007"


def _action_id(text: str) -> str:
    return format_action_id(parse_action_id(text))


def _scan_id(text: str) -> str:
    return format_scan_id(parse_scan_id(text))


def _date(text: str) -> str:
    parse_user_date(text)  # validate only; the history service converts it
    return text.strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smart_pc_diag",
        description="Smart PC Diagnostic and Auto-Repair System: find PC problems, "
                    "fix them with your consent, and undo any fix.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="show diagnostic messages")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    scan = sub.add_parser("scan", help="look for problems (read-only)")
    scan.add_argument("--category", type=_category_list,
                      help="comma-separated list: disk, drivers, processes, network")
    scan.add_argument("--details", action="store_true",
                      help="also print the raw data collected for each category")

    fix = sub.add_parser("fix", help="preview or apply the fix for one finding")
    fix.add_argument("finding_id", type=_argument(_finding_id), help="for example F-0007")
    fix.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    fix.add_argument("--force", action="store_true",
                     help="offer a fix even if it failed on this target in the last 30 days")

    undo = sub.add_parser("undo", help="reverse an applied fix")
    undo.add_argument("action_id", type=_argument(_action_id), help="for example A-0012")

    history = sub.add_parser("history", help="list past fixes and undos")
    history.add_argument("--category", help="one of: disk, drivers, processes, network")
    history.add_argument("--since", type=_argument(_date), help="YYYY-MM-DD (local time)")
    history.add_argument("--until", type=_argument(_date), help="YYYY-MM-DD (local time)")
    history.add_argument("--outcome", help="for example: failed, success, undone, declined")

    report = sub.add_parser("report", help="export the latest scan as JSON or offline HTML")
    report.add_argument("--format", choices=["html", "json"], required=True)
    report.add_argument("--out", required=True, help="output file path")
    report.add_argument("--scan", type=_argument(_scan_id),
                        help="a stored scan instead of the latest, e.g. S-0004")

    purge = sub.add_parser("purge", help="administrators: delete audit entries older than a date")
    purge.add_argument("--before", type=_argument(_date), required=True, help="YYYY-MM-DD (local time)")

    sub.add_parser("update-kb", help="download Device Manager error messages from Microsoft (needs internet)")
    serve = sub.add_parser("serve", help="start the local read-only JSON API on 127.0.0.1")
    serve.add_argument("--port", type=int, help="port number (1024-65535); default from the configuration")
    sub.add_parser("gui", help="open the graphical interface (needs PySide6)")
    return parser


# --------------------------------------------------------------------------
# Command handlers
# --------------------------------------------------------------------------

def _format_action(record: ActionRecord) -> str:
    return (f"{record.action_id:<8} {to_local_display(record.created_at):<20} "
            f"{record.fix_id:<11} {record.category.value:<10} {record.outcome.value:<20} "
            f"{record.target}")


def cmd_history(args: argparse.Namespace, context: AppContext) -> ExitCode:
    records = list_history(context, HistoryFilter(
        category=args.category, since=args.since, until=args.until, outcome=args.outcome,
    ))
    if not records:
        print("No actions match.")
        return ExitCode.OK
    print(f"{'ACTION':<8} {'WHEN (local)':<20} {'FIX':<11} {'CATEGORY':<10} {'OUTCOME':<20} TARGET")
    for record in records:
        print(_format_action(record))
    return ExitCode.OK


def _print_progress(event: ProgressEvent) -> None:
    name = event.category.value
    if event.stage == "started":
        print(f"[{name}] scanning...", file=sys.stderr)
    elif event.complete:
        print(f"[{name}] done in {event.duration_seconds:.1f} s", file=sys.stderr)
    else:
        print(f"[{name}] incomplete after {event.duration_seconds:.1f} s: {event.reason}",
              file=sys.stderr)


def _print_finding(finding: Finding, failed_before: ActionRecord | None = None) -> None:
    print(f"\n[{finding.severity.value.upper()}] {finding.finding_id or '-'}  {finding.title}")
    print(f"    {finding.explanation}")
    shown = finding.evidence[:3]
    for item in shown:
        print(f"    - {to_local_display(item.observed_at)}  {item.source}: {item.detail}")
    if len(finding.evidence) > len(shown):
        print(f"    - ... and {len(finding.evidence) - len(shown)} more")
    info = fix_info(finding.fix_id) if finding.fix_id else None
    if info is None:
        print("    Fix: none (report only)")
    elif failed_before is not None:      # FR-LOG-002: hidden unless --force
        print(f"    Fix: {info.fix_id} not offered: it failed on this item on "
              f"{to_local_display(failed_before.created_at)} ({failed_before.action_id}, "
              f"{failed_before.outcome.value}). Use 'fix {finding.finding_id} --force' to try again.")
    else:
        print(f"    Fix: {info.fix_id} {info.title} ({info.fix_class.value})"
              + (f"  ->  fix {finding.finding_id} --dry-run" if finding.finding_id else ""))


def run_scan(args: argparse.Namespace, context: AppContext | None, config: AppConfig) -> ExitCode:
    """Scan, diagnose, show findings, record the scan (FR-SCN-001/002/013, FR-UI-005)."""
    if context is not None:
        coordinator, rule_problems = create_scan_coordinator(context, _print_progress)
    else:  # audit log unavailable: scanning is still allowed (FR-ERR-004)
        system = WindowsSystemInfo()
        diagnoser = Diagnoser(config)
        rule_problems = list(diagnoser.rules.errors)
        coordinator = ScanCoordinator(build_default_collectors(config), windows_user=system.windows_user(),
                                      elevated=system.is_admin(), recorder=None, diagnoser=diagnoser,
                                      progress=_print_progress)
    for problem in rule_problems:
        print(f"Warning: {problem}", file=sys.stderr)

    print("Scanning (read-only, nothing will be changed). Press Ctrl+C to cancel.", file=sys.stderr)
    report = coordinator.run_blocking(args.category)

    if args.details:
        for category in report.scan.categories:
            print(f"\n== {category.value.upper()} (raw data) ==")
            for line in report.results[category].summary_lines():
                print(f"  {line}")

    for result in report.scan.category_results:
        if not result.complete:
            print(f"\nNote: {result.category.value} scan incomplete: {result.reason}")
    if report.diagnosis_error:
        print(f"\nError: diagnosis failed: {report.diagnosis_error}", file=sys.stderr)

    findings = report.findings
    if findings:
        print(f"\n{len(findings)} finding(s), most serious first:")
        for finding in findings:
            _print_finding(finding, recent_failure(context, finding) if context else None)
    else:
        print("\nNo problems found in the scanned categories.")

    print(f"\nScan status: {report.scan.status.value}")
    if report.recorded:
        print(f"Recorded as {report.scan.scan_id} in the audit log.")
    else:
        print(f"Warning: this scan was not recorded ({report.record_error}).", file=sys.stderr)

    if report.diagnosis_error:
        return ExitCode.FAILED
    serious = any(f.severity in (Severity.WARNING, Severity.CRITICAL) for f in findings)
    return ExitCode.FINDINGS if serious else ExitCode.OK


def cmd_scan(args: argparse.Namespace, context: AppContext) -> ExitCode:
    return run_scan(args, context, context.config)


class TerminalUI:
    """Shows fix previews and asks yes/no questions in the terminal (FR-REM-001)."""

    def show(self, text: str) -> None:
        print(text)

    def confirm(self, question: str) -> bool:
        try:
            answer = input(f"\n{question} [y/N] ")
        except EOFError:            # no keyboard (for example, input redirected): treat as "no"
            return False
        return answer.strip().lower() in ("y", "yes")


def _make_invoker(context: AppContext, ui=None) -> FixInvoker:
    return build_invoker(context, ui or TerminalUI())


def _report(outcome: FixOutcome) -> ExitCode:
    print(f"\nResult: {outcome.status}. {outcome.message}")
    for number, step in enumerate(outcome.manual_steps, start=1):
        print(f"  {number}. {step}")
    return ExitCode.OK if outcome.succeeded else ExitCode.FAILED


def cmd_fix(args: argparse.Namespace, context: AppContext) -> ExitCode:
    """Preview or apply the fix for one finding (FR-REM-001 to 011)."""
    return _report(_make_invoker(context).apply(args.finding_id, dry_run=args.dry_run, force=args.force))


def cmd_undo(args: argparse.Namespace, context: AppContext) -> ExitCode:
    """Reverse an applied fix (FR-REM-006)."""
    return _report(_make_invoker(context).undo(args.action_id))


def cmd_purge(args: argparse.Namespace, context: AppContext, ui=None) -> ExitCode:
    """Delete audit entries older than a date; administrators only (FR-LOG-005)."""
    ui = ui or TerminalUI()
    if not context.is_admin:
        print("Purging the audit log needs administrator rights. Nothing was deleted.", file=sys.stderr)
        return ExitCode.FAILED
    cutoff = parse_user_date(args.before)
    if not ui.confirm(f"Permanently delete audit entries from before {args.before}? Actions that are "
                      "in progress or whose undo failed are kept."):
        print("Nothing was deleted.")
        return ExitCode.OK
    with OperationLock(context.lock_path):
        actions, events = context.actions.purge_before(cutoff)
        context.journal.record(EventType.PURGE, windows_user=context.windows_user, elevated=True,
                               outcome="done", detail=f"before {cutoff}: {actions} action(s), "
                                                      f"{events} event(s) deleted")
    print(f"Deleted {actions} action record(s) and {events} audit event(s). The purge itself was logged.")
    return ExitCode.OK


def cmd_report(args: argparse.Namespace, context: AppContext) -> ExitCode:
    """Export a scan as JSON (FR-UI-002) or a self-contained HTML page (FR-UI-003)."""
    report = build_report(context, args.scan)
    text = render_json(report) if args.format == "json" else render_html(report)
    out = Path(args.out)
    try:
        write_atomically(out, text)
    except OSError as exc:
        print(f"Error: could not write {out}: {exc}", file=sys.stderr)
        return ExitCode.FAILED
    summary = report["summary"]
    print(f"Wrote {args.format.upper()} report for {report['scan']['scan_id']} to {out.resolve()} "
          f"({summary['findings']} finding(s): {summary['critical']} critical, "
          f"{summary['warning']} warning).")
    return ExitCode.OK


def cmd_update_kb(args: argparse.Namespace, context: AppContext) -> ExitCode:
    """Refresh the error-code descriptions from Microsoft Learn (opt-in, FR-KB-001)."""
    settings = context.config.knowledge_base
    print(f"Downloading Device Manager error messages from {settings.device_error_codes_url}")
    print("Only public web pages are requested; nothing about this PC is sent.")
    try:
        saved, problems = update_cache(settings.device_error_codes_url, settings.request_timeout_seconds,
                                       context.config.knowledge_cache_path)
    except ScrapeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return ExitCode.FAILED
    print(f"Saved {saved} error messages to {context.config.knowledge_cache_path}.")
    for problem in problems[:5]:
        print(f"  skipped: {problem}")
    if len(problems) > 5:
        print(f"  ... and {len(problems) - 5} more skipped")
    return ExitCode.OK


def cmd_serve(args: argparse.Namespace, context: AppContext) -> ExitCode:
    """Run the local read-only API until Ctrl+C (FR-API-001)."""
    config, system = context.config, context.system
    port = args.port or config.api.port
    if not 1024 <= port <= 65535:
        print("Error: --port must be between 1024 and 65535.", file=sys.stderr)
        return ExitCode.FAILED
    try:
        server = ApiServer(config.api.host, port, lambda: build_context(config, system))
    except OSError as exc:
        print(f"Error: cannot listen on {config.api.host}:{port}: {exc}", file=sys.stderr)
        return ExitCode.FAILED
    print(f"Read-only API running at {server.url}")
    print("Other endpoints: /api/v1/scans/latest, /api/v1/findings, /api/v1/history, /api/v1/report,")
    print("/api/v1/report.html. Only this PC can connect. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
    return ExitCode.OK


def start_up(context: AppContext) -> None:
    """Housekeeping and crash recovery before every command (Table 30, FR-ERR-005)."""
    result = run_start_up(context, TerminalUI())
    for note in result.notes:
        print(f"Note: {note}", file=sys.stderr)
    for warning in result.warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    for outcome in result.recoveries:
        print(f"Recovery of {outcome.action_id}: {outcome.status}. {outcome.message}")
        for number, step in enumerate(outcome.manual_steps, start=1):
            print(f"  {number}. {step}")


_HANDLERS: dict[str, Callable[[argparse.Namespace, AppContext], ExitCode]] = {
    "history": cmd_history,
    "scan": cmd_scan,
    "fix": cmd_fix,
    "undo": cmd_undo,
    "purge": cmd_purge,
    "report": cmd_report,
    "update-kb": cmd_update_kb,
    "serve": cmd_serve,
}


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None, context: AppContext | None = None) -> int:
    """Run one command and return its exit code.

    ``context`` can be passed in by tests; normally it is built here.
    """
    parser = build_parser()
    args = parser.parse_args(argv)  # bad arguments exit with code 2
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")

    if args.command == "gui":       # the GUI does its own start-up checks in the background
        from .gui.app import run_gui
        return run_gui([sys.argv[0]])

    owns_context = context is None
    try:
        if context is None:
            config = load_config()
            notice = first_run_notice(config)
            if notice:
                print(notice + "\n")
            try:
                context = build_context(config)
            except AuditLogUnavailable as exc:
                if args.command != "scan":
                    raise
                print(f"Warning: {exc}. The scan will run but cannot be recorded.", file=sys.stderr)
                return int(run_scan(args, None, config))
        start_up(context)
        return int(_HANDLERS[args.command](args, context))
    except SmartPcDiagError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return ExitCode.FAILED
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return ExitCode.FAILED
    except Exception:  # last line of defence: never crash with a traceback (NFR-REL-002)
        log.exception("Unexpected error")
        print("Unexpected error. Run again with --verbose for details.", file=sys.stderr)
        return ExitCode.FAILED
    finally:
        if owns_context and context is not None:
            context.close()
