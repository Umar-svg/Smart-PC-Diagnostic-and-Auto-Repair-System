"""Loading and validating correlation rules from JSON (FR-DIA-003, FR-ERR-006).

A bad rule never stops the program: it is skipped, the reason is logged, and
the remaining rules load. Checks:
* rule_id present and unique;
* at least two conditions from at least two different categories (FR-DIA-002
  is about combining evidence *across* categories);
* severity is Info, Warning or Critical (VR-01);
* window_minutes between 1 and 1440 (VR-06), default from the configuration;
* fix_id is null or an ID in the fix catalogue (VR-07);
* primary points at one of the conditions.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common.catalogue import FIX_CATALOGUE
from ..common.models import Category, Severity

log = logging.getLogger(__name__)

DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "rules.json"


@dataclass(frozen=True)
class Condition:
    category: Category
    kind: str                                  # exact kind, or a prefix ending in "*"
    details: dict[str, Any] = field(default_factory=dict)

    def matches(self, category: Category, kind: str, details: dict[str, Any]) -> bool:
        if category is not self.category:
            return False
        if self.kind.endswith("*"):
            if not kind.startswith(self.kind[:-1]):
                return False
        elif kind != self.kind:
            return False
        return all(details.get(key) == value for key, value in self.details.items())


@dataclass(frozen=True)
class Rule:
    rule_id: str
    title: str
    explanation: str
    category: Category
    conditions: tuple[Condition, ...]
    window_minutes: int
    severity: Severity
    fix_id: str | None
    primary: int = 0
    details: dict[str, Any] = field(default_factory=dict)
    target: str | None = None


@dataclass
class RuleSet:
    rules: list[Rule]
    errors: list[str]        # one line per skipped rule, for the log and the CLI


class RuleError(ValueError):
    pass


def _text(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuleError(f"'{key}' must be a non-empty string")
    return value.strip()


def _category(value: Any) -> Category:
    try:
        return Category(value)
    except ValueError as exc:
        raise RuleError(f"unknown category {value!r}") from exc


def parse_rule(raw: Any, default_window: int) -> Rule:
    if not isinstance(raw, dict):
        raise RuleError("a rule must be a JSON object")
    raw_conditions = raw.get("conditions")
    if not isinstance(raw_conditions, list) or len(raw_conditions) < 2:
        raise RuleError("'conditions' must list at least two conditions")
    conditions = []
    for item in raw_conditions:
        if not isinstance(item, dict):
            raise RuleError("each condition must be a JSON object")
        details = item.get("details", {})
        if not isinstance(details, dict):
            raise RuleError("a condition's 'details' must be an object")
        conditions.append(Condition(_category(item.get("category")), _text(item, "kind"), dict(details)))
    if len({c.category for c in conditions}) < 2:
        raise RuleError("conditions must come from at least two different categories")

    window = raw.get("window_minutes", default_window)
    if isinstance(window, bool) or not isinstance(window, int) or not 1 <= window <= 1440:
        raise RuleError("'window_minutes' must be a whole number from 1 to 1440")
    try:
        severity = Severity(raw.get("severity"))
    except ValueError as exc:
        raise RuleError("'severity' must be Info, Warning or Critical") from exc
    fix_id = raw.get("fix_id")
    if fix_id is not None and fix_id not in FIX_CATALOGUE:
        raise RuleError(f"fix_id {fix_id!r} is not in the fix catalogue")
    primary = raw.get("primary", 0)
    if isinstance(primary, bool) or not isinstance(primary, int) or not 0 <= primary < len(conditions):
        raise RuleError("'primary' must be the index of one of the conditions")
    details = raw.get("details", {})
    if not isinstance(details, dict):
        raise RuleError("'details' must be an object")
    target = raw.get("target")
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise RuleError("'target' must be a non-empty string when given")

    return Rule(
        rule_id=_text(raw, "rule_id"), title=_text(raw, "title"),
        explanation=_text(raw, "explanation"),
        category=_category(raw.get("category", conditions[primary].category.value)),
        conditions=tuple(conditions), window_minutes=window, severity=severity,
        fix_id=fix_id, primary=primary, details=dict(details), target=target,
    )


def parse_rules(raw: Any, default_window: int) -> RuleSet:
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        return RuleSet([], ["the rules file must be an object with a 'rules' list"])
    rules: list[Rule] = []
    errors: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw["rules"]):
        label = item.get("rule_id", f"#{index + 1}") if isinstance(item, dict) else f"#{index + 1}"
        try:
            rule = parse_rule(item, default_window)
            if rule.rule_id in seen:
                raise RuleError("duplicate rule_id")
        except RuleError as exc:
            message = f"rule {label} skipped: {exc}"
            log.warning(message)
            errors.append(message)
            continue
        seen.add(rule.rule_id)
        rules.append(rule)
    return RuleSet(rules, errors)


def load_rules(default_window: int, path: Path = DEFAULT_RULES_PATH) -> RuleSet:
    """Read the rules file. A missing or broken file means no rules, not a crash."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        message = f"rules file {path} could not be read: {exc}"
        log.warning(message)
        return RuleSet([], [message])
    return parse_rules(raw, default_window)
