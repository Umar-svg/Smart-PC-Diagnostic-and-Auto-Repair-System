"""CLI parsing, exit codes and the history command."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from smart_pc_diag.common.models import ActionState, Outcome
from smart_pc_diag.presentation.cli import ExitCode, main
from tests.unit.conftest import make_action


def test_history_empty(context, capsys):
    assert main(["history"], context=context) == ExitCode.OK
    assert "No actions match" in capsys.readouterr().out


def test_history_lists_and_filters(context, capsys):
    context.actions.create(make_action())
    for state in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED, ActionState.APPLYING):
        context.actions.transition("A-0001", state)
    context.actions.transition("A-0001", ActionState.ROLLED_BACK, Outcome.FAILED_ROLLED_BACK)
    context.actions.create(make_action(target="Wi-Fi"))

    assert main(["history", "--outcome", "failed"], context=context) == ExitCode.OK
    out = capsys.readouterr().out
    assert "A-0001" in out and "A-0002" not in out


def test_history_bad_filter_is_a_command_failure(context, capsys):
    assert main(["history", "--outcome", "exploded"], context=context) == ExitCode.FAILED
    assert "Unknown outcome" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["fix", "7"], ["undo", "F-0001"], ["scan", "--category", "printer"],
    ["history", "--since", "yesterday"], ["report", "--format", "pdf", "--out", "x"],
])
def test_invalid_arguments_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


def test_first_run_notice_shown_once(capsys, isolated_data_dir):
    assert main(["history"]) == ExitCode.OK
    assert "as-is" in capsys.readouterr().out
    assert main(["history"]) == ExitCode.OK
    assert "as-is" not in capsys.readouterr().out
    assert (isolated_data_dir / "audit.db").exists()


def test_python_dash_m_entry_point(isolated_data_dir):
    src = Path(__file__).resolve().parents[2] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    result = subprocess.run([sys.executable, "-m", "smart_pc_diag", "--version"],
                            capture_output=True, text=True, check=False, env=env)
    assert result.returncode == 0 and "smart_pc_diag" in result.stdout


class _FakeCollector:
    def __init__(self, category, problem=None):
        self.category, self.problem = category, problem

    async def collect(self):
        from smart_pc_diag.collection.models import CollectionResult
        result = CollectionResult(self.category)
        if self.problem:
            result.add_problem(self.problem)
        return result


def _fake_factory(problem_for=None):
    from smart_pc_diag.common.models import Category
    return lambda _config: {c: _FakeCollector(c, "needs admin" if c == problem_for else None)
                            for c in Category}


def test_scan_runs_selected_categories_and_records(context, capsys):
    context.collectors_factory = _fake_factory()
    assert main(["scan", "--category", "network,disk", "--details"], context=context) == ExitCode.OK
    captured = capsys.readouterr()
    assert "== NETWORK (raw data) ==" in captured.out and "== DISK (raw data) ==" in captured.out
    assert "DRIVERS" not in captured.out
    assert "Recorded as S-0001" in captured.out and "[network] done" in captured.err
    assert context.scans.latest().categories[0].value == "network"


def test_scan_shows_incomplete_category(context, capsys):
    from smart_pc_diag.common.models import Category
    context.collectors_factory = _fake_factory(Category.DISK)
    assert main(["scan"], context=context) == ExitCode.OK
    captured = capsys.readouterr()
    assert "Scan status: incomplete" in captured.out and "disk scan incomplete: needs admin" in captured.out


def test_scan_still_runs_when_audit_log_unavailable(monkeypatch, capsys):
    from smart_pc_diag.common.errors import AuditLogUnavailable
    from smart_pc_diag.presentation import cli
    monkeypatch.setattr(cli, "build_context", lambda _cfg: (_ for _ in ()).throw(AuditLogUnavailable("locked")))
    monkeypatch.setattr(cli, "build_default_collectors", _fake_factory())
    assert main(["scan", "--category", "disk"]) == ExitCode.OK
    captured = capsys.readouterr()
    assert "cannot be recorded" in captured.err and "not recorded" in captured.err


def test_history_needs_the_audit_log(monkeypatch, capsys):
    from smart_pc_diag.common.errors import AuditLogUnavailable
    from smart_pc_diag.presentation import cli
    monkeypatch.setattr(cli, "build_context", lambda _cfg: (_ for _ in ()).throw(AuditLogUnavailable("locked")))
    assert main(["history"]) == ExitCode.FAILED


def test_scan_exit_code_1_when_a_warning_is_found(context, capsys):
    """FR-UI-005: 1 = Warning or Critical findings exist."""
    from smart_pc_diag.collection.models import CollectionResult, DiskData, VolumeInfo
    from smart_pc_diag.common.models import Category

    class LowDisk:
        category = Category.DISK

        async def collect(self):
            gb = 1024 ** 3
            return CollectionResult(Category.DISK, DiskData(
                volumes=[VolumeInfo("C:", "", 118 * gb, 17 * gb, gb // 5)], health=[]))

    context.collectors_factory = lambda _config: {Category.DISK: LowDisk()}
    assert main(["scan", "--category", "disk"], context=context) == ExitCode.FINDINGS
    out = capsys.readouterr().out
    assert "[WARNING] F-0001  Drive C: is running out of space" in out
    assert "FIX-DSK-01" in out and "fix F-0001 --dry-run" in out


def test_fix_dry_run_then_apply_and_undo_from_the_cli(context, capsys, monkeypatch):
    """End to end through the CLI with fake Windows receivers."""
    from smart_pc_diag.windows import FakeSystemInfo
    from smart_pc_diag.windows.network_control import AdapterState
    from tests.unit.conftest import make_finding, make_scan
    from tests.unit.fakes_remediation import FakeNetwork, FakeRestorePoints, fix_context

    guid = "{11111111-2222-3333-4444-555555555555}"
    network = FakeNetwork(adapters={"Ethernet0": AdapterState("Ethernet0", True, True, True, guid)},
                          static_dns={guid: ["8.8.4.4"]})
    context.system = FakeSystemInfo(admin=True, user="alice")
    context.fix_context_factory = lambda config, system: fix_context(network, config=config)
    context.restore_point_factory = FakeRestorePoints
    [finding] = context.scans.save(make_scan([make_finding(
        fix_id="FIX-NET-02", target="Ethernet0", details={"adapter": "Ethernet0"})])).findings

    assert main(["fix", finding.finding_id, "--dry-run"], context=context) == ExitCode.OK
    assert "8.8.4.4  ->  automatic" in capsys.readouterr().out and network.static_dns[guid] == ["8.8.4.4"]

    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    assert main(["fix", finding.finding_id.lower()], context=context) == ExitCode.OK
    out = capsys.readouterr().out
    assert "Result: applied" in out and "undo A-0001" in out and network.static_dns[guid] == []

    assert main(["undo", "a-0001"], context=context) == ExitCode.OK
    assert "Result: undone" in capsys.readouterr().out and network.static_dns[guid] == ["8.8.4.4"]

    monkeypatch.setattr("builtins.input", lambda _prompt: (_ for _ in ()).throw(EOFError))
    [again] = context.scans.save(make_scan([make_finding(
        fix_id="FIX-NET-02", target="Ethernet0", details={"adapter": "Ethernet0"})])).findings
    assert main(["fix", again.finding_id], context=context) == ExitCode.OK   # no keyboard -> "no"
    assert "Result: declined" in capsys.readouterr().out
