"""Tests for the fix contract using a fake fix, so they run on any OS."""
import pytest

from pcdoctor.core.engine import Engine
from pcdoctor.core.fix import Finding, Fix, Reversibility, Severity
from pcdoctor.core.journal import Journal


class FakeFix(Fix):
    fix_id = "fake.set_value"
    description = "Set state['value'] to 'fixed'"
    reversibility = Reversibility.FULL

    def __init__(self, state, fail_apply=False, verify_result=True):
        self.state = state
        self.fail_apply = fail_apply
        self.verify_result = verify_result

    def snapshot(self, finding):
        return {"old": self.state["value"]}

    def apply(self, finding, snapshot):
        self.state["value"] = "fixed"
        if self.fail_apply:
            raise RuntimeError("boom")

    def verify(self, finding):
        return self.verify_result

    def undo(self, finding, snapshot):
        self.state["value"] = snapshot["old"]


def make(state, **kw):
    fix = FakeFix(state, **kw)
    engine = Engine(Journal(":memory:"), {fix.fix_id: fix})
    finding = Finding("fake.issue", "fake", "t", "d", Severity.WARNING, fix_id=fix.fix_id)
    return engine, finding


def test_apply_then_undo_restores_state():
    state = {"value": "broken"}
    engine, finding = make(state)
    result = engine.run_fix(finding)
    assert result.status == "applied" and state["value"] == "fixed"
    assert engine.undo(result.entry_id).status == "undone"
    assert state["value"] == "broken"


def test_failed_verification_rolls_back():
    state = {"value": "broken"}
    engine, finding = make(state, verify_result=False)
    result = engine.run_fix(finding)
    assert result.status == "rolled_back" and state["value"] == "broken"


def test_apply_exception_rolls_back():
    state = {"value": "broken"}
    engine, finding = make(state, fail_apply=True)
    result = engine.run_fix(finding)
    assert result.status == "rolled_back" and state["value"] == "broken"


def test_dry_run_changes_nothing():
    state = {"value": "broken"}
    engine, finding = make(state)
    assert engine.run_fix(finding, dry_run=True).status == "dry_run"
    assert state["value"] == "broken" and engine.journal.history() == []


def test_finding_without_fix_is_skipped():
    engine, _ = make({"value": "x"})
    report = Finding("x", "fake", "t", "d", Severity.CRITICAL)
    assert engine.run_fix(report).status == "skipped"


def test_cannot_undo_twice():
    state = {"value": "broken"}
    engine, finding = make(state)
    entry = engine.run_fix(finding).entry_id
    engine.undo(entry)
    assert engine.undo(entry).status == "error"


def test_undo_survives_reopening_the_journal(tmp_path):
    db = tmp_path / "j.db"
    state = {"value": "broken"}
    fix = FakeFix(state)
    entry = Engine(Journal(db), {fix.fix_id: fix}).run_fix(
        Finding("fake.issue", "fake", "t", "d", Severity.WARNING, fix_id=fix.fix_id)
    ).entry_id
    fresh = Engine(Journal(db), {fix.fix_id: fix})
    assert fresh.undo(entry).status == "undone" and state["value"] == "broken"
