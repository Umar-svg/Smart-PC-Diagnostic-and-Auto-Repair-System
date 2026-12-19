"""Domain model: IDs (VR-04), severities (VR-01), state machine (VR-02)."""
import pytest

from smart_pc_diag.common.errors import ValidationError
from smart_pc_diag.common.models import (
    ALLOWED_TRANSITIONS, IN_PROGRESS_STATES, ActionState, Category, Outcome, Severity,
    check_transition, format_action_id, format_finding_id, parse_action_id,
    parse_finding_id, validate_fix_id,
)
from smart_pc_diag.common.timeutil import (
    from_iso, iso_after, parse_user_date, to_iso, to_local_display, utc_now_iso,
)
from tests.unit.conftest import make_finding


class TestIds:
    def test_round_trip(self):
        assert format_finding_id(7) == "F-0007"
        assert parse_finding_id("F-0007") == 7
        assert parse_action_id(format_action_id(12)) == 12

    def test_lower_case_is_accepted(self):
        assert parse_finding_id("f-0007") == 7

    @pytest.mark.parametrize("bad", ["7", "F-7", "A-0001", "F-00x1", ""])
    def test_bad_finding_ids_rejected(self, bad):
        with pytest.raises(ValidationError):
            parse_finding_id(bad)

    @pytest.mark.parametrize("good", ["FIX-NET-01", "FIX-DRV-02", "FIX-DSK-01"])
    def test_valid_fix_ids(self, good):
        assert validate_fix_id(good) == good

    @pytest.mark.parametrize("bad", ["FIX-NET-1", "net.dns", "FIX-NETW-01", "fix-net-01"])
    def test_invalid_fix_ids(self, bad):
        with pytest.raises(ValidationError):
            validate_fix_id(bad)


class TestCategory:
    def test_parse_list_keeps_order_and_removes_duplicates(self):
        assert Category.parse_list("network, disk,network") == [Category.NETWORK, Category.DISK]

    def test_unknown_category_names_the_valid_ones(self):
        with pytest.raises(ValidationError, match="disk"):
            Category.parse_list("network,printer")

    def test_empty_is_rejected(self):
        with pytest.raises(ValidationError):
            Category.parse_list(" , ")


def test_severity_ranking_order():
    assert Severity.CRITICAL.rank > Severity.WARNING.rank > Severity.INFO.rank


class TestFinding:
    def test_without_fix_is_report_only(self):
        assert make_finding(fix_id=None).report_only
        assert not make_finding().report_only

    def test_rejects_bad_fix_id(self):
        with pytest.raises(ValidationError):
            make_finding(fix_id="reset-dns")

    def test_rejects_empty_title(self):
        with pytest.raises(ValidationError):
            make_finding(title="  ")


class TestStateMachine:
    def test_happy_path_is_allowed(self):
        path = [ActionState.PROPOSED, ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED,
                ActionState.APPLYING, ActionState.VERIFYING, ActionState.APPLIED,
                ActionState.UNDONE]
        for current, new in zip(path, path[1:]):
            check_transition(current, new)

    @pytest.mark.parametrize("current,new", [
        (ActionState.PROPOSED, ActionState.APPLIED),        # skipping confirmation
        (ActionState.DECLINED, ActionState.CONFIRMED),      # declined is final
        (ActionState.UNDONE, ActionState.APPLIED),
        (ActionState.CONFIRMED, ActionState.APPLYING),      # no snapshot, no fix (BR-02)
    ])
    def test_illegal_moves_rejected(self, current, new):
        with pytest.raises(ValidationError):
            check_transition(current, new)

    def test_every_state_has_an_entry(self):
        assert set(ALLOWED_TRANSITIONS) == set(ActionState)

    def test_final_states_are_not_in_progress(self):
        assert ActionState.APPLIED not in IN_PROGRESS_STATES
        assert ActionState.APPLYING in IN_PROGRESS_STATES


class TestOutcomeFilter:
    def test_failed_group(self):
        assert Outcome.UNDO_FAILED in Outcome.filter_group("failed")
        assert Outcome.SUCCESS not in Outcome.filter_group("FAILED")

    def test_exact_value(self):
        assert Outcome.filter_group("undone") == [Outcome.UNDONE]

    def test_unknown(self):
        with pytest.raises(ValidationError):
            Outcome.filter_group("exploded")


class TestTime:
    def test_stored_format_is_utc(self):
        assert utc_now_iso().endswith("+00:00")

    def test_naive_datetime_refused(self):
        from datetime import datetime
        with pytest.raises(ValidationError):
            to_iso(datetime(2026, 1, 1))

    def test_round_trip_and_display(self):
        stamp = iso_after(30)
        assert to_iso(from_iso(stamp)) == stamp
        assert len(to_local_display(stamp)) == 19

    def test_user_date_end_of_day_is_later(self):
        assert parse_user_date("2026-10-01", end_of_day=True) > parse_user_date("2026-10-01")

    def test_bad_user_date(self):
        with pytest.raises(ValidationError):
            parse_user_date("01/10/2026")
