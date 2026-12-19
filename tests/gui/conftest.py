"""Fixtures for GUI tests. They run without a screen (Qt "offscreen" platform).

Skipped automatically when PySide6 is not installed, so the core test suite
still runs on a machine without the GUI extra.
"""
from __future__ import annotations

import asyncio
import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from smart_pc_diag.application.context import build_context  # noqa: E402
from smart_pc_diag.collection.models import CollectionResult  # noqa: E402
from smart_pc_diag.common.models import Category  # noqa: E402
from smart_pc_diag.config import DATA_DIR_ENV_VAR, load_config  # noqa: E402
from smart_pc_diag.presentation.gui.components.themed import manager  # noqa: E402
from smart_pc_diag.presentation.gui.controller import AppController  # noqa: E402
from smart_pc_diag.presentation.gui.services import GuiBackend  # noqa: E402
from smart_pc_diag.presentation.gui.settings_store import GuiSettings, SettingsStore  # noqa: E402
from smart_pc_diag.windows import FakeSystemInfo  # noqa: E402
from smart_pc_diag.windows.live_metrics import (  # noqa: E402
    DiskUsage, FakeMetricsReader, HardwareSummary, LiveMetrics,
)
from tests.unit.fakes_remediation import FakeRestorePoints, fix_context  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    manager().apply("dark")
    yield app


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(tmp_path / "data"))
    return tmp_path / "data"


class FakeCollector:
    def __init__(self, category: Category, seconds: float = 0.0) -> None:
        self.category, self.seconds = category, seconds

    async def collect(self) -> CollectionResult:
        await asyncio.sleep(self.seconds)
        return CollectionResult(self.category)


class Env:
    """A backend on a temporary database with fake Windows parts."""

    def __init__(self, tmp_path, *, admin: bool = True, collector_seconds: float = 0.0, network=None) -> None:
        self.config = load_config()
        self.system = FakeSystemInfo(admin=admin, user="Umer")
        self.collector_seconds = collector_seconds
        self.network = network
        self.restore_points = FakeRestorePoints()
        self.metrics = FakeMetricsReader(
            LiveMetrics(12.0, 40.0, 16 * 2**30, int(6.4 * 2**30), [DiskUsage("C:\\", 256 * 2**30, 30 * 2**30)],
                        None, "Not reported by this PC's firmware"),
            HardwareSummary("TEST-PC", "Windows-11", "Test CPU", 8, 4, 16 * 2**30))
        self.backend = GuiBackend(self.config, system=self.system, context_factory=self.context,
                                  metrics_reader=self.metrics)
        self.store = SettingsStore(tmp_path / "gui_settings.json")

    def context(self):
        ctx = build_context(self.config, self.system)
        ctx.collectors_factory = lambda _c: {c: FakeCollector(c, self.collector_seconds) for c in Category}
        ctx.fix_context_factory = lambda _c, _s: fix_context(self.network, admin=self.system.is_admin())
        ctx.restore_point_factory = lambda: self.restore_points
        return ctx

    def controller(self, **settings) -> AppController:
        return AppController(self.backend, self.store, GuiSettings(**settings))


@pytest.fixture
def env(tmp_path, qapp):
    return Env(tmp_path)


def wait_until(condition, timeout: float = 10.0) -> None:
    """Process Qt events until ``condition()`` is true (fails the test on timeout)."""
    app = QApplication.instance()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")
