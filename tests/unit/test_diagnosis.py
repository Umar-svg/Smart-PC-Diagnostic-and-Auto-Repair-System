"""Diagnosis: finding builder, rules file, correlation, ranking (FR-DIA-001 to 005)."""
import copy
import json
import re
import time

import pytest

from smart_pc_diag.collection.models import (
    AdapterInfo, CollectionResult, DeviceProblem, DiskData, DiskHealth, DnsCheck, DriverData,
    GatewayCheck, NetworkData, ProcessData, ProcessUsage, VolumeInfo,
)
from smart_pc_diag.common.catalogue import FIX_CATALOGUE
from smart_pc_diag.common.models import Category, Evidence, Finding, Severity
from smart_pc_diag.config import load_config
from smart_pc_diag.diagnosis import Diagnoser, build_findings, correlate, load_rules, rank
from smart_pc_diag.diagnosis.rules import DEFAULT_RULES_PATH, RuleSet, parse_rules
from tests.unit.fakes import event

CONFIG = load_config()
NOW = "2026-12-09T17:00:00+00:00"
GB = 1024 ** 3


def result(category, data):
    return CollectionResult(category, data=data)


def adapter(name="Ethernet", ip="192.168.1.19", gateways=("192.168.1.1",), dns=("192.168.1.1",),
            static=(), connected=True):
    return AdapterInfo(name, "Intel", "{G}", 7, connected, True, (ip,), ("255.255.255.0",),
                       gateways, dns, static)


def build(*results):
    return build_findings(results, CONFIG, NOW)


def by_kind(findings, kind):
    return [f for f in findings if f.kind == kind]


# -- disk ------------------------------------------------------------------------

@pytest.mark.parametrize("free_gb,temp_gb,severity,fix", [
    (17.1, 0.2, Severity.WARNING, "FIX-DSK-01"),    # 14% free, like the first real scan
    (17.1, 0.0, Severity.WARNING, None),            # nothing to clean -> report-only
    (4.0, 1.0, Severity.CRITICAL, "FIX-DSK-01"),    # 3% free
])
def test_low_disk_space(free_gb, temp_gb, severity, fix):
    volume = VolumeInfo("C:", "", int(118.3 * GB), int(free_gb * GB), int(temp_gb * GB))
    [finding] = build(result(Category.DISK, DiskData(volumes=[volume], health=[])))
    assert finding.severity is severity and finding.fix_id == fix
    assert finding.report_only is (fix is None) and finding.target == "C:"


def test_enough_free_space_is_not_a_finding():
    volume = VolumeInfo("D:", "Data", 465 * GB, 110 * GB, 0)    # 24%
    assert build(result(Category.DISK, DiskData(volumes=[volume], health=[]))) == []


def test_smart_failure_is_critical_and_report_only():
    data = DiskData(health=[DiskHealth("X_0", "Samsung SSD", True, 5)])
    [finding] = build(result(Category.DISK, data))
    assert finding.severity is Severity.CRITICAL and finding.report_only


def test_disk_and_ntfs_events_become_separate_findings():
    data = DiskData(health=[], events=[event("disk", 7), event("disk", 51), event("Ntfs", 55)])
    findings = build(result(Category.DISK, data))
    assert len(by_kind(findings, "disk.event.io_error")[0].evidence) == 2
    assert len(by_kind(findings, "disk.event.filesystem_error")[0].evidence) == 1


# -- drivers ---------------------------------------------------------------------

@pytest.mark.parametrize("code,severity,fix", [
    (43, Severity.WARNING, "FIX-DRV-01"), (52, Severity.WARNING, "FIX-DRV-02"),
    (28, Severity.WARNING, None), (22, Severity.INFO, None),
])
def test_device_problem_codes(code, severity, fix):
    device = DeviceProblem("Wi-Fi", "PCI\\X", "Net", code, "meaning text.", "1.0")
    [finding] = build(result(Category.DRIVERS, DriverData(devices=[device])))
    assert finding.severity is severity and finding.fix_id == fix
    assert f"code {code} means" in finding.explanation    # never a bare code (NFR-USA-001)
    assert finding.details["device_class"] == "Net"


def test_driver_events_grouped_by_provider_and_id():
    events = [event("Display", 4101), event("Display", 4101, "2026-12-09T10:00:00+00:00"),
              event("Service Control Manager", 7026)]
    findings = build(result(Category.DRIVERS, DriverData(events=events)))
    reset = by_kind(findings, "driver.event.display_reset")[0]
    assert len(reset.evidence) == 2 and "2 time(s)" in reset.title
    assert by_kind(findings, "driver.event.boot_driver_failure")


# -- processes -------------------------------------------------------------------

def test_hung_heavy_and_crashing_processes():
    hung = ProcessUsage(13, "frozen.exe", 0, 1, True, "C:\\apps\\frozen.exe", ("frozen.exe",))
    heavy = ProcessUsage(10, "miner.exe", 85, 30, False)
    crashes = [event("Application Error", 1000, NOW, "game.exe", log="Application")] * 3 + \
              [event("Application Error", 1000, NOW, "notes.exe", log="Application")]
    data = ProcessData(sampling_seconds=10, hung=[hung], heavy=[heavy], crashes=crashes)
    findings = build(result(Category.PROCESSES, data))

    [h] = by_kind(findings, "process.hung")
    assert h.fix_id == "FIX-PRC-01" and h.target == "C:\\apps\\frozen.exe" and h.details["pid"] == 13
    [big] = by_kind(findings, "process.heavy")
    assert big.report_only and len(big.evidence) == 2 and "CPU" in big.title and "memory" in big.title
    crash = {f.target: f.severity for f in by_kind(findings, "process.crash")}
    assert crash == {"game.exe": Severity.WARNING, "notes.exe": Severity.INFO}


# -- network ---------------------------------------------------------------------

def test_offline_is_info_only():
    [finding] = build(result(Category.NETWORK, NetworkData(adapters=[adapter(connected=False)])))
    assert finding.kind == "network.offline" and finding.severity is Severity.INFO


def test_unreadable_adapters_give_no_network_findings():
    assert build(result(Category.NETWORK, NetworkData(adapters_read=False))) == []


def test_apipa_and_dead_gateway():
    data = NetworkData(adapters=[adapter(ip="169.254.3.4")],
                       gateway_checks=[GatewayCheck("Ethernet", "192.168.1.1", False, None),
                                       GatewayCheck("Wi-Fi", "10.0.0.1", False, None, "ICMP unavailable")])
    findings = build(result(Category.NETWORK, data))
    assert by_kind(findings, "network.apipa")[0].fix_id == "FIX-NET-04"
    [gateway] = by_kind(findings, "network.gateway_unreachable")
    assert gateway.fix_id == "FIX-NET-03" and gateway.target == "Ethernet"   # test that could not run: no finding


@pytest.mark.parametrize("static,answered,expected_fix", [
    (("8.8.4.4",), False, "FIX-NET-02"),    # hand-set server not answering -> back to DHCP
    ((), False, "FIX-NET-03"),              # DHCP-assigned server not answering -> reset adapter
    ((), True, "FIX-NET-01"),               # answered but could not resolve -> flush cache
])
def test_dns_failures_pick_the_right_fix(static, answered, expected_fix):
    data = NetworkData(adapters=[adapter(dns=("8.8.4.4",), static=static)], test_host="www.microsoft.com",
                       dns_checks=[DnsCheck("Ethernet", "8.8.4.4", answered, False, 2 if answered else None,
                                            None, "" if answered else "no answer within 3 s")])
    [finding] = build(result(Category.NETWORK, data))
    assert finding.fix_id == expected_fix and finding.details["server"] == "8.8.4.4"


def test_healthy_network_has_no_findings():
    data = NetworkData(adapters=[adapter()], gateway_checks=[GatewayCheck("Ethernet", "192.168.1.1", True, 0.0)],
                       dns_checks=[DnsCheck("Ethernet", "192.168.1.1", True, True, 0, 1, 4.0)])
    assert build(result(Category.NETWORK, data)) == []


# -- quality rules over every kind of finding ------------------------------------

def _everything_wrong():
    return [
        result(Category.DISK, DiskData(
            volumes=[VolumeInfo("C:", "", 100 * GB, 2 * GB, 1 * GB)],
            health=[DiskHealth("X", "Disk", True, 1)], events=[event("disk", 7), event("Ntfs", 55)])),
        result(Category.DRIVERS, DriverData(
            devices=[DeviceProblem("GPU", "PCI\\G", "Display", 43, "Windows stopped the device.", None)],
            events=[event("Display", 4101), event("Microsoft-Windows-Kernel-PnP", 219), event("Odd", 1)])),
        result(Category.PROCESSES, ProcessData(
            10, [ProcessUsage(1, "a.exe", 0, 0, True)], [ProcessUsage(2, "b.exe", 90, 40, False)],
            [event("Application Error", 1000, NOW, "c.exe", log="Application")])),
        result(Category.NETWORK, NetworkData(
            adapters=[adapter(ip="169.254.1.1", static=("1.2.3.4",), dns=("1.2.3.4",))],
            gateway_checks=[GatewayCheck("Ethernet", "192.168.1.1", False, None)],
            dns_checks=[DnsCheck("Ethernet", "1.2.3.4", False, False, None, None, "timeout")])),
    ]


def _sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text.strip()) if s]


def test_every_finding_meets_the_explanation_and_catalogue_rules():
    findings = build(*_everything_wrong())
    assert len({f.kind for f in findings}) >= 14
    for finding in findings:
        assert len(_sentences(finding.explanation)) <= 2, finding.explanation       # NFR-USA-001
        assert finding.evidence                                                       # Table 28
        assert finding.fix_id is None or finding.fix_id in FIX_CATALOGUE              # FR-DIA-005
        json.dumps(finding.details)                                                   # storable


# -- rules file ------------------------------------------------------------------

GOOD_RULE = json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))["rules"][0]


def test_bundled_rules_load_cleanly():
    rules = load_rules(10)
    assert [r.rule_id for r in rules.rules] == ["R-001", "R-002", "R-003"] and rules.errors == []


@pytest.mark.parametrize("change,reason", [
    ({"fix_id": "FIX-XXX-99"}, "fix catalogue"),
    ({"window_minutes": 0}, "1 to 1440"),
    ({"window_minutes": 1441}, "1 to 1440"),
    ({"severity": "Severe"}, "Info, Warning or Critical"),
    ({"primary": 5}, "primary"),
    ({"conditions": [{"category": "drivers", "kind": "a"}, {"category": "drivers", "kind": "b"}]},
     "different categories"),
    ({"conditions": [{"category": "drivers", "kind": "a"}]}, "at least two"),
    ({"conditions": [{"category": "printers", "kind": "a"}, {"category": "disk", "kind": "b"}]},
     "unknown category"),
    ({"title": ""}, "title"),
])
def test_invalid_rule_is_skipped_others_still_load(change, reason):
    bad = {**copy.deepcopy(GOOD_RULE), **change, "rule_id": "R-BAD"}
    ruleset = parse_rules({"rules": [bad, GOOD_RULE]}, 10)
    assert [r.rule_id for r in ruleset.rules] == ["R-001"]                       # FR-ERR-006
    assert len(ruleset.errors) == 1 and "R-BAD" in ruleset.errors[0] and reason in ruleset.errors[0]


def test_duplicate_ids_and_default_window():
    rule = {k: v for k, v in GOOD_RULE.items() if k != "window_minutes"}
    ruleset = parse_rules({"rules": [rule, rule]}, 25)
    assert ruleset.rules[0].window_minutes == 25 and "duplicate" in ruleset.errors[0]


def test_broken_rules_file_means_no_rules_not_a_crash(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text("{ not json")
    assert load_rules(10, path).rules == [] and load_rules(10, path).errors
    assert parse_rules([1, 2], 10).errors


# -- correlation (FR-DIA-002) ------------------------------------------------------

def _f(category, kind, when, severity=Severity.WARNING, details=None, fix=None, target="t"):
    return Finding(category=category, severity=severity, title=kind, explanation="x.", target=target,
                   kind=kind, fix_id=fix, details=details or {},
                   evidence=[Evidence("src", when, kind)])


def test_srs_example_display_reset_then_crash_within_10_minutes():
    findings = [_f(Category.DRIVERS, "driver.event.display_reset", "2026-12-09T14:02:00+00:00"),
                _f(Category.PROCESSES, "process.crash", "2026-12-09T14:05:00+00:00", target="game.exe"),
                _f(Category.DISK, "disk.low_space", NOW)]
    out = correlate(findings, load_rules(10).rules)
    [merged] = [f for f in out if f.rule_id]
    assert merged.rule_id == "R-001" and merged.severity is Severity.CRITICAL
    assert merged.fix_id == "FIX-DRV-02" and merged.details["device_class"] == "Display"
    assert [e.observed_at[11:16] for e in merged.evidence] == ["14:02", "14:05"]
    assert len(out) == 2                                     # two merged into one, disk untouched


def test_events_too_far_apart_are_not_correlated():
    findings = [_f(Category.DRIVERS, "driver.event.display_reset", "2026-12-09T14:02:00+00:00"),
                _f(Category.PROCESSES, "process.crash", "2026-12-09T14:30:00+00:00")]
    assert all(f.rule_id is None for f in correlate(findings, load_rules(10).rules))


def test_window_found_among_many_evidence_items():
    reset = _f(Category.DRIVERS, "driver.event.display_reset", "2026-12-01T08:00:00+00:00")
    reset.evidence.append(Evidence("src", "2026-12-09T14:02:00+00:00", "later reset"))
    crash = _f(Category.PROCESSES, "process.crash", "2026-12-09T14:11:00+00:00")
    assert any(f.rule_id == "R-001" for f in correlate([reset, crash], load_rules(10).rules))


def test_condition_details_filter():
    gateway = _f(Category.NETWORK, "network.gateway_unreachable", NOW, target="Ethernet")
    display_dev = _f(Category.DRIVERS, "driver.device_problem", NOW, details={"device_class": "Display"})
    net_dev = _f(Category.DRIVERS, "driver.device_problem", NOW,
                 details={"device_class": "Net", "device_id": "PCI\\NIC"}, target="PCI\\NIC")
    rules = load_rules(10).rules
    assert all(f.rule_id is None for f in correlate([gateway, display_dev], rules))
    [merged] = [f for f in correlate([gateway, display_dev, net_dev], rules) if f.rule_id]
    assert merged.rule_id == "R-003" and merged.target == "PCI\\NIC"          # primary = device
    assert merged.details["device_id"] == "PCI\\NIC" and merged.fix_id == "FIX-DRV-01"


def test_a_finding_is_merged_only_once():
    crash = _f(Category.PROCESSES, "process.crash", NOW)
    findings = [_f(Category.DRIVERS, "driver.event.display_reset", NOW),
                _f(Category.DISK, "disk.event.io_error", NOW), crash]
    out = correlate(findings, load_rules(10).rules)
    assert [f.rule_id for f in out if f.rule_id] == ["R-001"]      # R-002 finds no unused crash


# -- ranking (FR-DIA-004) ----------------------------------------------------------

def test_rank_by_severity_then_evidence_count():
    info = _f(Category.DISK, "a", NOW, Severity.INFO)
    warn_one = _f(Category.DISK, "b", NOW)
    warn_two = _f(Category.DISK, "c", NOW)
    warn_two.evidence.append(Evidence("src", NOW, "second"))
    critical = _f(Category.NETWORK, "d", NOW, Severity.CRITICAL)
    assert rank([info, warn_one, critical, warn_two]) == [critical, warn_two, warn_one, info]


# -- end to end and performance ----------------------------------------------------

def test_diagnoser_end_to_end_ranks_correlated_first():
    results = _everything_wrong()
    results[1].data.events.append(event("Display", 4101, NOW))
    findings = Diagnoser(CONFIG).diagnose(results, now=NOW)
    assert findings[0].severity is Severity.CRITICAL
    assert any(f.rule_id == "R-001" for f in findings)


def test_200_rules_against_1000_findings_under_2_seconds():
    """NFR-SCL-001."""
    rules = parse_rules({"rules": [
        {**GOOD_RULE, "rule_id": f"R-{i:03d}",
         "conditions": [{"category": "drivers", "kind": f"kind.{i % 50}"},
                        {"category": "processes", "kind": f"kind.{(i + 1) % 50}"}]}
        for i in range(200)]}, 10)
    assert len(rules.rules) == 200
    categories = [Category.DRIVERS, Category.PROCESSES, Category.DISK, Category.NETWORK]
    findings = [_f(categories[i % 4], f"kind.{i % 50}", f"2026-12-09T{(i % 24):02d}:{(i % 60):02d}:00+00:00")
                for i in range(1000)]
    started = time.perf_counter()
    correlate(findings, rules.rules)
    assert time.perf_counter() - started < 2.0


def test_ruleset_type_is_reusable():
    assert Diagnoser(CONFIG, RuleSet([], [])).diagnose([]) == []


def test_evidence_text_never_contains_line_breaks():
    """The first real admin scan printed a garbled line for event 7026."""
    raw_event = event("Service Control Manager", 7026, NOW, "\r\nvmci\r\n")
    [finding] = build(result(Category.DRIVERS, DriverData(events=[raw_event])))
    detail = finding.evidence[0].detail
    assert "\r" not in detail and "\n" not in detail and detail.endswith("(vmci)")


def test_evidence_uses_first_non_empty_event_field():
    """Event 7026 on the team lead's PC had an empty first field and the driver name after it."""
    raw_event = event("Service Control Manager", 7026, NOW, "\r\n", "vmci")
    [finding] = build(result(Category.DRIVERS, DriverData(events=[raw_event])))
    assert finding.evidence[0].detail.endswith("(vmci)")
