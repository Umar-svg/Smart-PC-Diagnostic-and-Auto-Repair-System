"""Cross-category correlation (FR-DIA-002) and ranking (FR-DIA-004).

How a rule fires, in plain terms:
1. For each condition, find the findings that match it (category + kind,
   optionally some detail values).
2. Look for a time window of ``window_minutes`` in which every condition has
   at least one piece of evidence. Example: a display-driver reset at 14:02
   and a game crash at 14:05 fit inside a 10-minute window.
3. If such a window exists, the matching findings are replaced by ONE
   correlated finding that carries all of their evidence, the rule's severity
   and the rule's fix.

Each finding is merged at most once, so the result never depends on two
rules fighting over the same evidence: rules are applied in file order.
"""
from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from ..common.errors import ValidationError
from ..common.models import Evidence, Finding
from ..common.timeutil import from_iso
from .rules import Rule


def _evidence_times(finding: Finding) -> list[datetime]:
    times = []
    for item in finding.evidence:
        try:
            times.append(from_iso(item.observed_at))
        except ValidationError:
            continue  # evidence without a usable time cannot take part in correlation
    return sorted(times)


def _find_window(per_condition: Sequence[list[datetime]], window: timedelta) -> datetime | None:
    """Earliest start t such that every list has a time within [t, t + window]."""
    for start in sorted(t for times in per_condition for t in times):
        end = start + window
        if all(_has_time_between(times, start, end) for times in per_condition):
            return start
    return None


def _has_time_between(sorted_times: list[datetime], start: datetime, end: datetime) -> bool:
    index = bisect.bisect_left(sorted_times, start)
    return index < len(sorted_times) and sorted_times[index] <= end


def _apply_rule(rule: Rule, findings: list[Finding],
                times: dict[int, list[datetime]]) -> tuple[Finding, list[Finding]] | None:
    candidates: list[list[Finding]] = []
    for condition in rule.conditions:
        matching = [f for f in findings
                    if f.rule_id is None and condition.matches(f.category, f.kind, f.details)]
        if not matching:
            return None
        candidates.append(matching)

    per_condition = [sorted(t for f in group for t in times[id(f)]) for group in candidates]
    window = timedelta(minutes=rule.window_minutes)
    start = _find_window(per_condition, window)
    if start is None:
        return None
    end = start + window

    used: list[Finding] = []
    primary: Finding | None = None
    for index, group in enumerate(candidates):
        in_window = [f for f in group if _has_time_between(times[id(f)], start, end)]
        if index == rule.primary:
            primary = in_window[0]
        used += [f for f in in_window if all(f is not u for u in used)]
    assert primary is not None  # every condition has at least one finding in the window

    evidence: list[Evidence] = sorted((e for f in used for e in f.evidence),
                                      key=lambda e: e.observed_at)
    merged = Finding(
        category=rule.category, severity=rule.severity, kind=f"correlated.{rule.rule_id}",
        title=rule.title, explanation=rule.explanation,
        target=rule.target or primary.target, fix_id=rule.fix_id, rule_id=rule.rule_id,
        details={**primary.details, **rule.details,
                 "correlated_kinds": sorted({f.kind for f in used})},
        evidence=evidence,
    )
    return merged, used


def correlate(findings: Iterable[Finding], rules: Iterable[Rule]) -> list[Finding]:
    """Apply every rule once, in order; return the new list of findings."""
    current = list(findings)
    times = {id(f): _evidence_times(f) for f in current}
    for rule in rules:
        outcome = _apply_rule(rule, current, times)
        if outcome is None:
            continue
        merged, used = outcome
        used_ids = {id(f) for f in used}
        current = [f for f in current if id(f) not in used_ids] + [merged]
        times[id(merged)] = _evidence_times(merged)
    return current


def rank(findings: Iterable[Finding]) -> list[Finding]:
    """Severity first, then number of evidence items, highest first (FR-DIA-004)."""
    return sorted(findings, key=lambda f: (-f.severity.rank, -len(f.evidence),
                                           f.category.value, f.title))
