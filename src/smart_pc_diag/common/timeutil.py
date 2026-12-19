"""Time helpers (VR-03).

Everything is stored in UTC as ISO 8601 text and converted to the user's
local time zone only when it is shown on screen or in a report.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .errors import ValidationError


def utc_now() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    """Store format: ``2026-12-09T16:58:03+00:00`` (always UTC, seconds precision)."""
    if moment.tzinfo is None:
        raise ValidationError("Refusing to store a timestamp without a time zone.")
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def utc_now_iso() -> str:
    return to_iso(utc_now())


def from_iso(text: str) -> datetime:
    """Parse a stored timestamp back into an aware UTC datetime."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"'{text}' is not an ISO 8601 timestamp.") from exc
    if moment.tzinfo is None:
        raise ValidationError(f"Timestamp '{text}' has no time zone.")
    return moment.astimezone(timezone.utc)


def iso_after(days: int, start: datetime | None = None) -> str:
    """Timestamp ``days`` days after ``start`` (default: now). Used for expiry dates."""
    return to_iso((start or utc_now()) + timedelta(days=days))


def iso_before(days: int, start: datetime | None = None) -> str:
    """Timestamp ``days`` days before ``start`` (default: now). Used for look-back windows."""
    return to_iso((start or utc_now()) - timedelta(days=days))


def to_local_display(text: str) -> str:
    """Convert a stored UTC timestamp to local time for display."""
    local = from_iso(text).astimezone()
    return local.strftime("%Y-%m-%d %H:%M:%S")


def parse_user_date(text: str, end_of_day: bool = False) -> str:
    """Turn a user-typed date (``2026-10-01``) in local time into a stored UTC timestamp.

    With ``end_of_day`` the result is the last second of that local day, so
    ``--until 2026-10-01`` includes everything that happened on the 1st.
    """
    try:
        day = datetime.strptime(text.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError(f"'{text}' is not a date. Use the form YYYY-MM-DD.") from exc
    if end_of_day:
        day = day + timedelta(days=1) - timedelta(seconds=1)
    return to_iso(day.astimezone())  # naive -> local zone -> UTC
