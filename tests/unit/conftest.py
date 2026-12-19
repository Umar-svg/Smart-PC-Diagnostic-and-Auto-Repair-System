"""Shared fixtures. Every test runs without Windows and without touching the real data folder."""
from __future__ import annotations

import pytest

from smart_pc_diag.application.context import AppContext, build_context
from smart_pc_diag.common.models import (
    ActionRecord, Category, Evidence, Finding, Scan, Severity,
)
from smart_pc_diag.common.timeutil import utc_now_iso
from smart_pc_diag.config import DATA_DIR_ENV_VAR, load_config
from smart_pc_diag.windows import FakeSystemInfo


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Point the data folder at a temp dir for every test."""
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.fixture
def context() -> AppContext:
    ctx = build_context(load_config(), FakeSystemInfo(admin=False, user="alice"),
                        database_path=":memory:")
    yield ctx
    ctx.close()


def make_finding(**overrides) -> Finding:
    values = dict(
        category=Category.NETWORK, severity=Severity.WARNING,
        title="DNS server not answering",
        explanation="The DNS server 10.0.0.1 did not answer within 3 seconds.",
        target="Ethernet0",
        evidence=[Evidence("DNS test", utc_now_iso(), "timeout after 3 s")],
        fix_id="FIX-NET-02",
    )
    values.update(overrides)
    return Finding(**values)


def make_scan(findings: list[Finding] | None = None) -> Scan:
    now = utc_now_iso()
    return Scan(started_at=now, finished_at=now, categories=list(Category),
                findings=findings if findings is not None else [make_finding()],
                windows_user="alice")


def make_action(**overrides) -> ActionRecord:
    now = utc_now_iso()
    values = dict(fix_id="FIX-NET-02", target="Ethernet0", category=Category.NETWORK,
                  windows_user="alice", elevated=True, created_at=now, updated_at=now,
                  finding_id="F-0001")
    values.update(overrides)
    return ActionRecord(**values)
