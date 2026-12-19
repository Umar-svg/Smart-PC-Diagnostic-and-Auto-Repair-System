"""Diagnosis layer: finding builder, JSON correlation rules, ranking.

``Diagnoser.diagnose`` is the one entry point the application layer calls:
raw collection results in, ranked findings out.
"""
from __future__ import annotations

from collections.abc import Iterable

from ..collection.models import CollectionResult
from ..common.models import Finding
from ..common.timeutil import utc_now_iso
from ..config import AppConfig
from .finding_builder import build_findings
from .rule_engine import correlate, rank
from .rules import RuleSet, load_rules


class Diagnoser:
    def __init__(self, config: AppConfig, rules: RuleSet | None = None) -> None:
        self.config = config
        self.rules = rules if rules is not None else load_rules(config.correlation_window_minutes)

    def diagnose(self, results: Iterable[CollectionResult], now: str | None = None) -> list[Finding]:
        findings = build_findings(results, self.config, now or utc_now_iso())
        return rank(correlate(findings, self.rules.rules))


__all__ = ["Diagnoser", "RuleSet", "build_findings", "correlate", "load_rules", "rank"]
