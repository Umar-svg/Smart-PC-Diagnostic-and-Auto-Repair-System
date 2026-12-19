"""GUI support services: finding status, health score, scan summaries, live metrics."""
from __future__ import annotations

from smart_pc_diag.application import overview_service as ov
from smart_pc_diag.common.catalogue import FIX_CATALOGUE
from smart_pc_diag.common.models import ActionState, Category, Outcome, ScanStatus, Severity
from smart_pc_diag.windows.live_metrics import (
    DiskUsage, FakeMetricsReader, HardwareSummary, LiveMetrics, PsutilMetricsReader,
    kelvin_tenths_to_celsius, plausible_celsius,
)
from tests.unit.conftest import make_action, make_finding, make_scan


def test_every_fix_has_a_risk_level_and_reason():
    for info in FIX_CATALOGUE.values():
        assert info.risk in ("Low", "Medium", "High")
        assert info.risk_reason


def test_status_ignores_declined_and_uses_latest_real_action(context):
    assert ov.status_from_actions([]) == ov.OPEN
    applied = make_action(state=ActionState.APPLIED)
    declined = make_action(state=ActionState.DECLINED)
    assert ov.status_from_actions([declined, applied]) == ov.FIXED
    assert ov.status_from_actions([make_action(state=ActionState.ROLLED_BACK)]) == ov.FIX_FAILED
    assert ov.status_from_actions([make_action(state=ActionState.APPLYING)]) == ov.IN_PROGRESS
    assert ov.status_from_actions([make_action(state=ActionState.UNDONE)]) == ov.UNDONE


def test_finding_status_reads_the_audit_log(context):
    scan = context.scans.save(make_scan())
    finding = scan.findings[0]
    assert ov.finding_status(context, finding) == ov.OPEN
    action = context.actions.create(make_action(finding_id=finding.finding_id))
    context.actions.transition(action.action_id, ActionState.CONFIRMED)
    assert ov.finding_status(context, finding) == ov.IN_PROGRESS
    context.actions.transition(action.action_id, ActionState.SNAPSHOT_SAVED)
    context.actions.transition(action.action_id, ActionState.APPLYING)
    context.actions.transition(action.action_id, ActionState.VERIFYING)
    context.actions.transition(action.action_id, ActionState.APPLIED, Outcome.SUCCESS)
    assert ov.finding_status(context, finding) == ov.FIXED


def test_health_score_formula_and_bands():
    w = make_finding(severity=Severity.WARNING)
    c = make_finding(severity=Severity.CRITICAL)
    i = make_finding(severity=Severity.INFO)
    assert ov.health_score([]).score == 100
    assert ov.health_score([]).label == "Good"
    score = ov.health_score([(w, ov.OPEN), (c, ov.OPEN), (i, ov.OPEN)])
    assert score.score == 100 - 10 - 25 - 2 and score.label == "Fair"
    assert ov.health_score([(c, ov.FIXED)]).score == 100           # fixed findings do not count
    assert ov.health_score([(c, ov.OPEN)] * 5).score == 0           # never below zero
    assert ov.health_score([(c, ov.OPEN)] * 2).label == "Needs attention"


def test_scan_summaries_count_severities_and_type(context):
    context.scans.save(make_scan([make_finding(severity=Severity.CRITICAL),
                                  make_finding(severity=Severity.INFO)]))
    quick = make_scan([])
    quick.categories = list(ov.QUICK_SCAN)
    quick.status = ScanStatus.CANCELLED
    context.scans.save(quick)
    rows = ov.list_scan_summaries(context)
    assert [r.scan_id for r in rows] == ["S-0002", "S-0001"]
    assert rows[0].scan_type == "Quick" and rows[0].status == "cancelled" and rows[0].findings == 0
    assert rows[1].scan_type == "Full" and (rows[1].critical, rows[1].info) == (1, 1)
    assert rows[1].duration_seconds is not None and rows[1].duration_seconds >= 0


def test_overview_without_scans(context):
    overview = ov.build_overview(context)
    assert overview.latest_scan is None and overview.health is None and overview.scan_count == 0


def test_overview_counts_pending_repairs(context):
    context.scans.save(make_scan([make_finding(), make_finding(fix_id=None, category=Category.DISK)]))
    overview = ov.build_overview(context)
    assert overview.pending_repairs == 1
    assert overview.health.score == 80


def test_temperature_conversion_and_sanity():
    assert kelvin_tenths_to_celsius(3232) == 50.1
    assert plausible_celsius(50.0)
    assert not plausible_celsius(-273.1)
    assert not plausible_celsius(300.0)


class _Wmi:
    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail

    def query(self, wql, namespace="root\\cimv2"):
        from smart_pc_diag.common.errors import WindowsApiError
        if self.fail:
            raise WindowsApiError("not supported")
        return self.rows


def test_real_reader_reads_this_machine_and_reports_missing_temperature():
    metrics = PsutilMetricsReader(_Wmi([], fail=True)).read()
    assert metrics.cpu_percent is not None and 0 <= metrics.cpu_percent <= 100
    assert metrics.memory_total_bytes and metrics.memory_total_bytes > 0
    assert metrics.temperature_celsius is None and metrics.temperature_note


def test_real_reader_uses_plausible_thermal_zone_value():
    reader = PsutilMetricsReader(_Wmi([{"CurrentTemperature": 3232}, {"CurrentTemperature": 0}]))
    assert reader._temperature()[0] == 50.1
    assert PsutilMetricsReader(_Wmi([{"CurrentTemperature": 2732}]))._temperature()[0] is None


def test_disk_usage_percent_and_fake_reader():
    assert DiskUsage("C:\\", 100, 25).used_percent == 75.0
    assert DiskUsage("X:", 0, 0).used_percent == 0.0
    fake = FakeMetricsReader(LiveMetrics(10.0, 20.0, 8, 2),
                             HardwareSummary("pc", "Windows-11", "cpu", 8, 4, 8))
    assert fake.read().cpu_percent == 10.0 and fake.reads == 1
