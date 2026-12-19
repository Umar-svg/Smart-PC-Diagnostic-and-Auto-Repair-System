"""Turns the user's history filters into a query (FR-LOG-003)."""
from __future__ import annotations

from dataclasses import dataclass

from ..common.errors import ValidationError
from ..common.models import ActionRecord, Category, Finding, Outcome
from ..common.timeutil import iso_before, parse_user_date
from .context import AppContext


@dataclass(frozen=True)
class HistoryFilter:
    """Filters exactly as the user typed them; all optional."""

    category: str | None = None
    since: str | None = None      # YYYY-MM-DD, local time
    until: str | None = None      # YYYY-MM-DD, local time
    outcome: str | None = None    # e.g. "failed"


def list_history(context: AppContext, filters: HistoryFilter) -> list[ActionRecord]:
    """Validate the filters and return matching actions, newest first."""
    category = None
    if filters.category:
        parsed = Category.parse_list(filters.category)
        if len(parsed) != 1:
            raise ValidationError("History can be filtered by one category at a time.")
        category = parsed[0]

    since = parse_user_date(filters.since) if filters.since else None
    until = parse_user_date(filters.until, end_of_day=True) if filters.until else None
    if since and until and since > until:
        raise ValidationError("--since must be on or before --until.")

    outcomes = Outcome.filter_group(filters.outcome) if filters.outcome else None
    return context.actions.history(category=category, since=since, until=until, outcomes=outcomes)


def recent_failure(context: AppContext, finding: Finding) -> ActionRecord | None:
    """The latest failure of this finding's fix on the same target within 30 days (FR-LOG-002)."""
    if finding.fix_id is None:
        return None
    lookback = iso_before(context.config.remediation.failed_fix_lookback_days)
    failures = context.actions.failed_since(finding.fix_id, finding.target, lookback)
    return failures[0] if failures else None
