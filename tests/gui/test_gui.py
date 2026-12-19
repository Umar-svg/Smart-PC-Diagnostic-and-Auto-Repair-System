"""GUI behaviour, run offscreen: navigation, real data, scanning, repairs, settings."""
from __future__ import annotations

import json

from PySide6.QtWidgets import QPushButton

from smart_pc_diag.application import overview_service as ov
from smart_pc_diag.common.catalogue import fix_info
from smart_pc_diag.common.models import ActionState, Category, ScanStatus
from smart_pc_diag.presentation.gui import icons
from smart_pc_diag.presentation.gui.components.dialogs import ConfirmRepairDialog
from smart_pc_diag.presentation.gui.components.themed import manager
from smart_pc_diag.presentation.gui.controller import friendly_message
from smart_pc_diag.presentation.gui.main_window import MainWindow
from smart_pc_diag.presentation.gui.settings_store import GuiSettings, SettingsStore
from smart_pc_diag.presentation.gui.theme import DARK, LIGHT, stylesheet
from tests.gui.conftest import Env, wait_until
from tests.gui.sample_data import seed
from tests.unit.conftest import make_finding, make_scan
from tests.unit.test_phase5 import network_with_dns


def window_for(env, **settings):
    controller = env.controller(**settings)
    window = MainWindow(controller)
    window.show()
    return controller, window


def seeded(env):
    ctx = env.context()
    ids = seed(ctx)
    ctx.close()
    return ids


# ---------------------------------------------------------------- shell & navigation

def test_window_has_all_seven_pages_and_header_follows_navigation(env):
    controller, window = window_for(env)
    assert list(window.pages) == ["dashboard", "scan", "findings", "repair", "history", "reports", "settings"]
    assert set(window.sidebar.buttons) == set(window.pages)
    for key, page in window.pages.items():
        window.show_page(key)
        assert window.header.title.text() == page.title
        assert window.header.description.text() == page.description
        assert window.sidebar.buttons[key].isChecked()
    controller.navigate_requested.emit("history")
    assert window.current_page is window.pages["history"]
    window.close()


def test_header_shows_user_role_and_status(env):
    env.system._admin = False
    controller, window = window_for(env)
    texts = [w.text() for w in window.header.findChildren(type(window.header.title))]
    assert "Umer" in texts and "Standard user" in texts
    assert window.header.status.text() == "Ready"
    window.set_database_problem("disk is read-only")
    assert window.header.status.text() == "Audit log unavailable"
    window.close()


def test_notifications_count_and_mark_read(env):
    controller, window = window_for(env)
    controller.notify("One", "first", "info")
    controller.notify("Two", "second", "warning")
    assert window.header.count.text() == "2" and window.header.count.isVisibleTo(window)
    controller.mark_read()
    assert not window.header.count.isVisibleTo(window)
    assert controller.notifications[0].title == "Two"
    window.close()


# ---------------------------------------------------------------- dashboard

def test_dashboard_without_scans_shows_empty_state_and_live_metrics(env):
    controller, window = window_for(env)
    page = window.pages["dashboard"]
    wait_until(lambda: page.overview is not None and env.metrics.reads > 0)
    wait_until(lambda: page.cpu_meter.value.text() == "12%")
    assert page.ring.score is None
    assert "No scan" in page.last_scan.text()
    assert page.temp_value.text() == "Not available"           # never a made-up temperature
    assert page.mem_meter.value.text() == "40%"
    window.close()


def test_dashboard_with_data_shows_real_health_score(env):
    seeded(env)
    controller, window = window_for(env)
    page = window.pages["dashboard"]
    wait_until(lambda: page.overview is not None and page.overview.latest_scan is not None)
    # 1 critical, 3 warning, 1 info open: 100 - 25 - 30 - 2 = 43
    assert page.ring.score == 43
    assert page.health_label.text() == "Needs attention"
    assert page.overview.pending_repairs == 3
    assert "S-0003" in page.last_scan.text()
    window.close()


# ---------------------------------------------------------------- findings

def test_findings_filters_and_detail(env):
    seeded(env)
    controller, window = window_for(env)
    window.show_page("findings")
    page = window.pages["findings"]
    wait_until(lambda: page.model.rowCount() == 5)
    assert page.proxy.rowCount() == 5
    page.severity.setCurrentText("Critical")
    assert page.proxy.rowCount() == 1
    page.severity.setCurrentIndex(0)
    page.category.setCurrentText("Network")
    assert page.proxy.rowCount() == 1
    page.category.setCurrentIndex(0)
    page.search.setText("chrome")
    assert page.proxy.rowCount() == 1
    page.search.clear()
    page.table.selectRow(0)                     # sorted: Critical first
    titles = [w.text() for w in page.detail.findChildren(type(page.count))]
    assert "Display driver keeps crashing" in titles
    assert any("Roll the device back" in t for t in titles)     # recommended action
    window.close()


def test_older_scan_findings_cannot_be_fixed(env):
    ids = seeded(env)
    controller, window = window_for(env)
    window.show_page("findings")
    page = window.pages["findings"]
    wait_until(lambda: page.model.rowCount() == 5)
    page.select_scan(ids["old"])
    wait_until(lambda: page.model.rowCount() == 1)
    assert not page.is_latest and page.notice.isVisibleTo(window)
    page.table.selectRow(0)
    apply = [b for b in page.detail.findChildren(QPushButton) if "Apply" in b.text()]
    assert apply and not apply[0].isEnabled()
    window.close()


def test_findings_empty_state(env):
    controller, window = window_for(env)
    window.show_page("findings")
    page = window.pages["findings"]
    wait_until(lambda: page.state.title.text() == "No findings yet")
    window.close()


# ---------------------------------------------------------------- scanning

def test_scan_runs_in_background_and_is_recorded(env):
    controller, window = window_for(env)
    window.show_page("scan")
    page = window.pages["scan"]
    results = []
    controller.scan_finished.connect(results.append)
    page.full.selected.emit()
    page.start_button.click()
    assert controller.activity == "scan" and not page.start_button.isEnabled()
    wait_until(lambda: results)
    report = results[0].report
    assert report.recorded and report.scan.status is ScanStatus.COMPLETED
    assert set(report.scan.categories) == set(Category)
    assert page.status.text() == "Completed" and page.percent.text() == "100%"
    assert controller.activity == "" and page.start_button.isEnabled()
    assert controller.notifications[0].title == "Scan finished"
    window.close()


def test_scan_can_be_cancelled_and_keeps_partial_results(tmp_path, qapp):
    env = Env(tmp_path, collector_seconds=20)
    controller, window = window_for(env)
    results = []
    controller.scan_finished.connect(results.append)
    assert controller.start_scan(list(ov.QUICK_SCAN))
    assert not controller.start_scan(list(ov.FULL_SCAN))       # one operation at a time
    controller.cancel_scan()
    wait_until(lambda: results, timeout=5)
    assert results[0].report.scan.status is ScanStatus.CANCELLED
    assert results[0].report.recorded
    assert window.pages["scan"].status.text() == "Cancelled"
    window.close()


# ---------------------------------------------------------------- repairs

def _env_with_dns_finding(tmp_path):
    env = Env(tmp_path, network=network_with_dns(["8.8.4.4"]))
    ctx = env.context()
    scan = ctx.scans.save(make_scan([make_finding(target="Ethernet0")]))
    ctx.close()
    return env, scan.findings[0].finding_id


def _row(env, finding_id):
    _scan, rows = env.backend.finding_rows()
    return next(r for r in rows if r.finding.finding_id == finding_id)


def test_declining_the_confirmation_changes_nothing(tmp_path, qapp):
    env, finding_id = _env_with_dns_finding(tmp_path)
    controller, window = window_for(env)
    seen = []
    controller.confirm_handler = lambda dialog: (seen.append(dialog), False)[1]
    controller.result_handler = lambda dialog: None
    assert controller.apply_fix(_row(env, finding_id))
    wait_until(lambda: controller.activity == "")
    dialog = seen[0]
    assert "What will change" in dialog.preview.toPlainText()
    assert dialog.cancel_button.isDefault()                    # Enter never applies a fix
    assert env.network.static_dns  # untouched
    assert _row(env, finding_id).status == ov.OPEN
    actions = env.backend.actions()
    assert actions[0].state is ActionState.DECLINED
    window.close()


def test_confirmed_fix_is_applied_and_can_be_undone(tmp_path, qapp):
    env, finding_id = _env_with_dns_finding(tmp_path)
    controller, window = window_for(env)
    controller.confirm_handler = lambda dialog: True
    results = []
    controller.result_handler = lambda dialog: results.append(dialog.windowTitle())
    assert controller.apply_fix(_row(env, finding_id))
    wait_until(lambda: results)
    assert _row(env, finding_id).status == ov.FIXED
    [applied] = env.backend.undoable_actions()
    assert controller.notifications[0].title.endswith("applied")
    assert "Repair Center" in controller.notifications[0].text     # GUI wording, not CLI commands

    window.show_page("repair")
    page = window.pages["repair"]
    wait_until(lambda: page.undo_model.rowCount() == 1)
    page.undo_table.selectRow(0)
    assert page.undo_button.isEnabled()
    page.undo_button.click()
    wait_until(lambda: len(results) == 2)
    assert env.backend.undoable_actions() == []
    assert env.backend.actions()[0].state is ActionState.UNDONE
    assert _row(env, finding_id).status == ov.UNDONE
    window.close()


def test_preview_is_a_dry_run(tmp_path, qapp):
    env, finding_id = _env_with_dns_finding(tmp_path)
    controller, window = window_for(env)
    got = []
    controller.preview_fix(finding_id, lambda text, outcome: got.append((text, outcome)))
    wait_until(lambda: got)
    text, outcome = got[0]
    assert outcome.status == "dry-run" and "FIX-NET-02" in text
    assert env.backend.actions() == []                         # not even a "declined" record
    window.close()


def test_admin_only_fix_is_blocked_for_standard_user(tmp_path, qapp):
    env, finding_id = _env_with_dns_finding(tmp_path)
    env.system._admin = False
    controller, window = window_for(env)
    window.show_page("repair")
    page = window.pages["repair"]
    wait_until(lambda: page.available_model.rowCount() == 1)
    page.available_table.selectRow(0)
    apply = [b for b in page.findChildren(QPushButton) if b.text().startswith("Apply fix")]
    assert apply and not apply[0].isEnabled()
    assert page.admin_banner.isVisibleTo(window)
    window.close()


def test_confirm_dialog_high_risk_needs_tick_and_typed_id(qapp):
    dialog = ConfirmRepairDialog(title="t", preview="p", question="q?", info=fix_info("FIX-DRV-02"),
                                 require_typed_id=True)
    assert not dialog.apply_button.isEnabled()
    dialog.understand.setChecked(True)
    assert not dialog.apply_button.isEnabled()
    dialog.typed.setText("fix-drv-02")
    assert dialog.apply_button.isEnabled()
    low = ConfirmRepairDialog(title="t", preview="p", question="q?", info=fix_info("FIX-NET-01"),
                              require_typed_id=True)
    assert low.apply_button.isEnabled() and low.cancel_button.isDefault()


def test_friendly_messages_replace_cli_commands():
    assert "Repair Center" in friendly_message("Fixed: ok. To reverse it: undo A-0007")
    assert "Try again anyway" in friendly_message("... in the last 30 days, so it is not offered again. "
                                                  "Add --force to try anyway.")


# ---------------------------------------------------------------- history & reports

def test_history_lists_scans_and_filters_actions(env):
    seeded(env)
    controller, window = window_for(env)
    window.show_page("history")
    page = window.pages["history"]
    wait_until(lambda: page.scan_model.rowCount() == 3 and page.action_model.rowCount() == 2)
    page.outcome.setCurrentIndex(1)       # Succeeded
    wait_until(lambda: page.action_model.rowCount() == 1)
    page.since.setText("not a date")
    page._load_actions()
    wait_until(lambda: page.filter_error.isVisibleTo(window))
    assert "YYYY-MM-DD" in page.filter_error.text.text()
    window.close()


def test_reports_export_html_and_json(env, tmp_path):
    seeded(env)
    controller, window = window_for(env)
    window.show_page("reports")
    page = window.pages["reports"]
    wait_until(lambda: page.data is not None)
    assert page.issue_model.rowCount() == 5
    assert page.save_to(tmp_path / "r.html", "html")
    assert page.save_to(tmp_path / "r.json", "json")
    assert "<html" in (tmp_path / "r.html").read_text(encoding="utf-8").lower()
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["summary"]["critical"] == 1 and "actions" not in data
    assert not page.save_to(tmp_path / "missing" / "r.json", "json")
    assert page.export_banner.kind == "critical"
    window.close()


# ---------------------------------------------------------------- settings & theme

def test_settings_are_saved_and_theme_switches(env):
    controller, window = window_for(env)
    page = window.pages["settings"]
    page.light.setChecked(True)
    assert manager().palette is LIGHT
    saved = json.loads(env.store.path.read_text(encoding="utf-8"))
    assert saved["theme"] == "light"
    page.refresh_rate.setCurrentIndex(0)
    assert env.store.load().metrics_refresh_seconds == 0
    page.dark.setChecked(True)
    assert manager().palette is DARK
    window.close()


def test_settings_store_rejects_bad_values(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    assert store.load() == GuiSettings()
    store.path.write_text('{"theme": "purple", "metrics_refresh_seconds": 3, "notify_scan_finished": "yes"}')
    loaded = store.load()
    assert loaded.theme == "dark" and loaded.metrics_refresh_seconds == 2 and loaded.notify_scan_finished is True
    store.path.write_text("not json")
    assert store.load() == GuiSettings() and store.load_problem


def test_repair_confirmation_cannot_be_disabled():
    assert not any("confirm" in name and "skip" in name for name in GuiSettings.__dataclass_fields__)


def test_every_icon_renders_in_both_themes(qapp):
    for name in icons.ICON_NAMES:
        for color in (DARK.text, LIGHT.text):
            assert not icons.pixmap(name, color, 18).isNull()
    assert "QPushButton#Primary" in stylesheet(DARK)


def test_startup_check_runs_in_background(env):
    controller, window = window_for(env)
    done = []
    controller.start_up(done.append, lambda msg: done.append(msg))
    wait_until(lambda: done)
    assert not isinstance(done[0], str) and done[0].recoveries == []
    window.close()


# ---------------------------------------------------------------- accessibility (NFR-USA-004)

def test_text_colours_meet_wcag_aa_contrast():
    from smart_pc_diag.presentation.gui.theme import contrast_ratio
    for p in (DARK, LIGHT):
        backgrounds = [p.window, p.card, p.raised, p.sidebar, p.card_hover]
        for fg in (p.text, p.text_muted, p.text_faint, p.accent, p.critical, p.warning, p.info, p.success):
            for bg in backgrounds:
                assert contrast_ratio(fg, bg) >= 4.5, (p.name, fg, bg)
        for tone in ("critical", "warning", "info", "success"):     # badge text on badge background
            assert contrast_ratio(getattr(p, tone), getattr(p, tone + "_bg")) >= 4.5, (p.name, tone)
        assert contrast_ratio(p.accent_text, p.accent) >= 4.5          # primary buttons


def test_pages_open_with_keyboard_shortcuts_and_controls_take_focus(env):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit
    controller, window = window_for(env)
    shortcuts = {s.key().toString(QKeySequence.SequenceFormat.PortableText) for s in
                 window.findChildren(__import__("PySide6.QtGui", fromlist=["QShortcut"]).QShortcut)}
    assert {f"Ctrl+{n}" for n in range(1, 8)} <= shortcuts
    for widget in window.findChildren(QAbstractButton) + window.findChildren(QComboBox) + \
            window.findChildren(QLineEdit):
        # Skip Qt's own internals: the table corner button, the clear button inside a text box.
        if widget.objectName().startswith("qt_") or isinstance(widget.parent(), QLineEdit):
            continue
        assert widget.focusPolicy() != Qt.FocusPolicy.NoFocus, widget
    window.close()


def test_run_gui_starts_window_runs_startup_and_quits(env, isolated_data_dir):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from smart_pc_diag.presentation.gui.app import run_gui
    isolated_data_dir.mkdir(parents=True, exist_ok=True)
    (isolated_data_dir / ".first_run_done").write_text("shown\n")      # skip the modal notice
    seen = {}

    def close_soon():
        windows = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w.windowTitle()]
        seen["titles"] = [w.windowTitle() for w in windows]
        for w in windows:
            w.close()
        QApplication.instance().quit()

    QTimer.singleShot(800, close_soon)
    assert run_gui([], backend=env.backend, settings_store=env.store) == 0
    assert "Smart PC Diagnostic and Auto-Repair System" in seen["titles"]
