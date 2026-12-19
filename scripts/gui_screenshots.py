"""Developer tool: render every GUI page to PNG files for visual review.

Uses a temporary data folder with SAMPLE audit-log data (tests/gui/sample_data.py)
and slow fake collectors for the scan-progress picture. Nothing on the machine
is changed. Live CPU/memory/drive readings are real.

    python scripts/gui_screenshots.py OUTPUT_DIR [dark|light]

Works without a display: set QT_QPA_PLATFORM=offscreen.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
    theme_name = sys.argv[2] if len(sys.argv) > 2 else "dark"
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    import os
    os.environ["SMART_PC_DIAG_HOME"] = str(tmp / "data")

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from smart_pc_diag.application.context import build_context
    from smart_pc_diag.collection.models import CollectionResult
    from smart_pc_diag.config import load_config
    from smart_pc_diag.presentation.gui.components.dialogs import ConfirmRepairDialog
    from smart_pc_diag.presentation.gui.components.themed import manager
    from smart_pc_diag.presentation.gui.controller import AppController
    from smart_pc_diag.presentation.gui.main_window import MainWindow
    from smart_pc_diag.presentation.gui.services import GuiBackend
    from smart_pc_diag.presentation.gui.settings_store import GuiSettings, SettingsStore
    from smart_pc_diag.common.catalogue import fix_info
    from smart_pc_diag.windows import FakeSystemInfo
    from smart_pc_diag.windows.live_metrics import PsutilMetricsReader
    from tests.gui.sample_data import seed

    class SlowCollector:
        def __init__(self, category, seconds):
            self.category, self.seconds = category, seconds

        async def collect(self):
            await asyncio.sleep(self.seconds)
            return CollectionResult(self.category)

    config = load_config()
    system = FakeSystemInfo(admin=True, user="Umer")
    delays = iter([0.4, 30, 30, 30])

    def make_context():
        ctx = build_context(config, system)
        ctx.collectors_factory = lambda _c: {c: SlowCollector(c, d) for c, d in
                                             zip(__import__("smart_pc_diag.common.models",
                                                            fromlist=["x"]).Category,
                                                 [0.3, 30, 30, 30])}
        return ctx

    seeding = build_context(config, system)
    seed(seeding)
    seeding.close()
    _ = delays

    app = QApplication([])
    store = SettingsStore(tmp / "gui.json")
    settings = GuiSettings(theme=theme_name)
    manager().apply(settings.theme)
    backend = GuiBackend(config, system=system, context_factory=make_context,
                         metrics_reader=PsutilMetricsReader(None))
    controller = AppController(backend, store, settings)
    window = MainWindow(controller)
    window.resize(1440, 900)
    window.show()
    controller.notify("Scan finished", "3 finding(s) at Warning or above need your attention.", "warning")
    controller.notify("Maintenance", "Deleted 1 expired quarantine folder(s).", "info")

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)

    def shoot(name: str, widget=None) -> None:
        pump(0.6)
        (widget or window).grab().save(str(out / f"{theme_name}-{name}.png"))

    def run() -> None:
        for key in ("dashboard", "findings", "repair", "history", "reports", "settings"):
            window.show_page(key)
            pump(1.2)
            shoot(key)
        page = window.pages["findings"]
        window.show_page("findings")
        page.table.selectRow(1)
        shoot("findings-selected")
        dialog = ConfirmRepairDialog(
            title="Apply fix for F-0002", preview="Fix FIX-DRV-02: Roll back the display driver\n"
            "For finding F-0002: Display driver keeps crashing\n\nWhat will change:\n"
            "  - NVIDIA GeForce GTX 1650 driver: 31.0.15.5222  ->  31.0.15.3699 (previous package)\n\n"
            "Fix class: reversible\nUndo: Reinstall the saved driver package; restore point as backup\n"
            "Needs administrator rights.", question="Apply FIX-DRV-02 (reversible; undo: reinstall the saved "
            "driver package)?", info=fix_info("FIX-DRV-02"), target="NVIDIA GeForce GTX 1650",
            require_typed_id=True, parent=window)
        dialog.resize(620, 560)
        dialog.show()
        shoot("confirm-dialog", dialog)
        dialog.close()
        window.show_page("scan")
        controller.start_scan(list(__import__("smart_pc_diag.common.models", fromlist=["x"]).Category))
        pump(2.0)
        shoot("scan-running")
        controller.cancel_scan()
        pump(2.5)
        shoot("scan-cancelled")
        window.header.menu.popup(window.header.bell.mapToGlobal(window.header.bell.rect().bottomLeft()))
        pump(0.5)
        shoot("notifications", window.header.menu)
        window.header.menu.close()
        controller.wait_for_workers()
        app.quit()

    QTimer.singleShot(300, run)
    app.exec()
    print(f"Screenshots written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
