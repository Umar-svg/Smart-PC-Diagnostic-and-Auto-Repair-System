"""Scan coordinator: concurrency, incomplete categories, cancel, recording."""
import asyncio

from smart_pc_diag.application.scan_coordinator import ScanCoordinator, ScanRecorder
from smart_pc_diag.audit import AuditJournal, Database, ScanRepository
from smart_pc_diag.collection.models import CollectionResult
from smart_pc_diag.common.models import Category, ScanStatus


class SlowCollector:
    def __init__(self, category, delay=0.0, error=None, problem=None):
        self.category, self.delay, self.error, self.problem = category, delay, error, problem

    async def collect(self):
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        result = CollectionResult(self.category)
        if self.problem:
            result.add_problem(self.problem)
        return result


def _recorder():
    db = Database(":memory:")
    return ScanRecorder(ScanRepository(db), AuditJournal(db), retention_count=50), db


def _coordinator(collectors, recorder=None, events=None, timeout=5.0):
    return ScanCoordinator({c.category: c for c in collectors}, windows_user="alice", elevated=False,
                           recorder=recorder, progress=(events.append if events is not None else None),
                           collector_timeout=timeout)


def test_categories_run_in_parallel_and_are_recorded():
    recorder, db = _recorder()
    events = []
    collectors = [SlowCollector(c, delay=0.2) for c in Category]

    async def timed():
        loop = asyncio.get_running_loop()
        start = loop.time()
        report = await _coordinator(collectors, recorder, events).run()
        return report, loop.time() - start

    report, elapsed = asyncio.run(timed())
    assert elapsed < 0.5                          # 4 x 0.2 s at once, not 0.8 s
    assert report.scan.status is ScanStatus.COMPLETED and report.recorded
    assert report.scan.scan_id == "S-0001"
    assert recorder.scans.get("S-0001").windows_user == "alice"
    assert [e.event_type for e in reversed(recorder.journal.recent())] == ["scan started", "scan finished"]
    assert sorted(e.stage for e in events) == ["finished"] * 4 + ["started"] * 4
    db.close()


def test_crash_timeout_and_missing_collector_make_scan_incomplete():
    collectors = [SlowCollector(Category.DISK, error=RuntimeError("boom")),
                  SlowCollector(Category.NETWORK, delay=1.0),
                  SlowCollector(Category.PROCESSES, problem="access denied")]
    report = asyncio.run(_coordinator(collectors, timeout=0.1).run(list(Category)))
    reasons = {r.category: r.reason for r in report.scan.category_results}
    assert report.scan.status is ScanStatus.INCOMPLETE
    assert "boom" in reasons[Category.DISK]
    assert "stopped after" in reasons[Category.NETWORK]
    assert "no collector" in reasons[Category.DRIVERS]
    assert reasons[Category.PROCESSES] == "access denied"
    assert not report.recorded and "not available" in report.record_error


def test_partial_category_list_and_duplicates():
    report = asyncio.run(_coordinator([SlowCollector(c) for c in Category]).run(
        [Category.NETWORK, Category.DISK, Category.NETWORK]))
    assert report.scan.categories == [Category.NETWORK, Category.DISK]
    assert set(report.results) == {Category.NETWORK, Category.DISK}


def test_cancel_keeps_finished_categories():
    recorder, db = _recorder()
    coordinator = _coordinator([SlowCollector(Category.DISK), SlowCollector(Category.NETWORK, delay=5)],
                               recorder)

    async def cancel_midway():
        task = asyncio.create_task(coordinator.run([Category.DISK, Category.NETWORK]))
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return coordinator.finish(ScanStatus.CANCELLED)

    report = asyncio.run(cancel_midway())
    assert report.scan.status is ScanStatus.CANCELLED and report.recorded
    assert report.results[Category.DISK].complete
    assert "cancelled" in report.results[Category.NETWORK].reason
    db.close()


def test_run_blocking_turns_ctrl_c_into_cancelled():
    class CtrlC:
        category = Category.DISK

        async def collect(self):
            raise KeyboardInterrupt

    report = _coordinator([CtrlC()]).run_blocking([Category.DISK])
    assert report.scan.status is ScanStatus.CANCELLED


def test_unwritable_log_still_returns_results():
    recorder, db = _recorder()
    db.close()   # every write now fails
    report = asyncio.run(_coordinator([SlowCollector(Category.DISK)], recorder).run([Category.DISK]))
    assert report.results[Category.DISK].complete
    assert not report.recorded and report.record_error


class _FixedDiagnoser:
    def __init__(self, findings=None, error=None):
        self.findings, self.error = findings or [], error

    def diagnose(self, results):
        if self.error:
            raise self.error
        return list(self.findings)


def test_findings_are_diagnosed_and_saved_with_the_scan():
    from tests.unit.conftest import make_finding
    recorder, db = _recorder()
    diagnoser = _FixedDiagnoser([make_finding(kind="network.dns_failure", details={"server": "8.8.8.8"})])
    report = asyncio.run(ScanCoordinator({Category.NETWORK: SlowCollector(Category.NETWORK)},
                                         windows_user="u", elevated=True, recorder=recorder,
                                         diagnoser=diagnoser).run([Category.NETWORK]))
    assert report.findings[0].finding_id == "F-0001"
    assert recorder.scans.get_finding("F-0001").details == {"server": "8.8.8.8"}
    db.close()


def test_a_diagnosis_crash_keeps_the_collected_data():
    coordinator = ScanCoordinator({Category.DISK: SlowCollector(Category.DISK)}, windows_user="u",
                                  elevated=False, diagnoser=_FixedDiagnoser(error=RuntimeError("bug")))
    report = asyncio.run(coordinator.run([Category.DISK]))
    assert report.diagnosis_error == "bug" and report.results[Category.DISK].complete


# -- GUI entry point: cancelling from another thread keeps finished categories ---------

def test_run_cancellable_stops_slow_collectors_and_keeps_finished_ones(context):
    import asyncio
    import threading
    import time as _time

    from smart_pc_diag.application.scan_coordinator import ScanCoordinator, ScanRecorder
    from smart_pc_diag.collection.models import CollectionResult
    from smart_pc_diag.common.models import Category, ScanStatus

    class Collector:
        def __init__(self, category, seconds):
            self.category, self.seconds = category, seconds

        async def collect(self):
            await asyncio.sleep(self.seconds)
            return CollectionResult(self.category)

    collectors = {Category.DISK: Collector(Category.DISK, 0.0), Category.NETWORK: Collector(Category.NETWORK, 30)}
    coordinator = ScanCoordinator(collectors, windows_user="u", elevated=False,
                                  recorder=ScanRecorder(context.scans, context.journal, 50))
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = _time.monotonic()
    report = coordinator.run_cancellable([Category.DISK, Category.NETWORK], cancel)
    assert _time.monotonic() - started < 5
    assert report.scan.status is ScanStatus.CANCELLED and report.recorded
    results = {r.category: r.complete for r in report.scan.category_results}
    assert results == {Category.DISK: True, Category.NETWORK: False}


def test_run_cancellable_completes_without_cancel(context):
    import threading

    from smart_pc_diag.application.scan_coordinator import ScanCoordinator
    from smart_pc_diag.collection.models import CollectionResult
    from smart_pc_diag.common.models import Category, ScanStatus

    class Quick:
        category = Category.DISK

        async def collect(self):
            return CollectionResult(Category.DISK)

    coordinator = ScanCoordinator({Category.DISK: Quick()}, windows_user="u", elevated=False)
    report = coordinator.run_cancellable([Category.DISK], threading.Event())
    assert report.scan.status is ScanStatus.COMPLETED
