"""Starts the graphical interface (``python -m smart_pc_diag gui`` or SmartPCDiagGUI.exe).

Start-up order:
1. load config.json (a broken file is shown in a dialog, not a traceback);
2. show the as-is notice the very first time (NFR-LEG-002);
3. open the window;
4. in the background: housekeeping and crash recovery (``application.startup``).
   A fix a crash left half-done is offered for completion or undo in the
   normal confirmation dialog (FR-ERR-005).
"""
from __future__ import annotations

import logging
import sys
from collections.abc import Sequence

from ...common.errors import SmartPcDiagError
from ...config import load_config

log = logging.getLogger(__name__)


def _missing_qt_message() -> str:
    if getattr(sys, "frozen", False):       # running as SmartPCDiag.exe, which is built without Qt
        return "This is the command-line program. For the graphical interface, start SmartPCDiagGUI.exe."
    return ("The graphical interface needs PySide6, which is not installed.\n"
            "Install it with:  pip install \"smart-pc-diag[gui]\"   (or: pip install PySide6-Essentials)\n"
            "The command-line interface works without it: python -m smart_pc_diag --help")


def run_gui(argv: Sequence[str] | None = None, *, backend=None, settings_store=None) -> int:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print(_missing_qt_message(), file=sys.stderr)
        return 1

    from ...application.context import first_run_notice
    from .components.themed import manager
    from .controller import AppController
    from .main_window import MainWindow
    from .services import GuiBackend
    from .settings_store import SettingsStore

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(list(argv or sys.argv))
    app.setApplicationName("Smart PC Diagnostic")
    app.setOrganizationName("SmartPCDiag")
    font = QFont("Segoe UI Variable Text")
    font.setPointSizeF(10)
    app.setFont(font)

    store = settings_store or SettingsStore()
    settings = store.load()
    manager().apply(settings.theme)

    try:
        backend = backend or GuiBackend(load_config())
    except SmartPcDiagError as exc:
        QMessageBox.critical(None, "Smart PC Diagnostic", f"The settings file could not be loaded:\n\n{exc}")
        return 1

    notice = first_run_notice(backend.config)
    if notice:
        QMessageBox.information(None, "Before you start", notice)

    controller = AppController(backend, store, settings)
    window = MainWindow(controller)
    window.show()

    def startup_done(result) -> None:
        for text in result.notes:
            controller.notify("Maintenance", text, "info")
        for text in result.warnings:
            controller.notify("Maintenance problem", text, "warning")
        for outcome in result.recoveries:
            controller.notify(f"Interrupted fix: {outcome.status}", outcome.message, "warning")
        controller.data_changed.emit()

    def startup_failed(message: str) -> None:
        window.set_database_problem(message)
        controller.notify("Audit log unavailable", f"{message} Scans still work but cannot be saved, "
                                                   "and no fix can run.", "critical")

    controller.start_up(startup_done, startup_failed)
    return app.exec()


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    return run_gui()
