"""The GUI's own preferences (theme, default scan, notifications, refresh rate).

These are display preferences for one Windows user, so they live in that
user's application-data folder (``%APPDATA%\\SmartPCDiag\\gui_settings.json``),
not in the shared ``config.json`` that holds the diagnostic thresholds.

Safety rule: there is no setting that turns repair confirmation off. Every
fix is always previewed and confirmed (FR-REM-001, BR-01). The two repair
settings here can only add caution.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ...common.files import write_atomically

log = logging.getLogger(__name__)

SETTINGS_FILE_NAME = "gui_settings.json"
REFRESH_CHOICES = (0, 2, 5, 10)          # seconds; 0 = live readings off
THEMES = ("dark", "light")
SCAN_TYPES = ("quick", "full")
SEVERITY_LEVELS = ("Info", "Warning", "Critical")


@dataclass
class GuiSettings:
    theme: str = "dark"
    default_scan: str = "quick"
    metrics_refresh_seconds: int = 2
    notify_scan_finished: bool = True
    notify_min_severity: str = "Warning"
    notify_repair_result: bool = True
    # Extra caution for repairs (confirmation itself can never be switched off):
    type_fix_id_for_high_risk: bool = True
    show_technical_preview: bool = True

    def normalised(self) -> "GuiSettings":
        """Replace any invalid value (hand-edited file) with its default."""
        default = GuiSettings()
        if self.theme not in THEMES:
            self.theme = default.theme
        if self.default_scan not in SCAN_TYPES:
            self.default_scan = default.default_scan
        if self.metrics_refresh_seconds not in REFRESH_CHOICES:
            self.metrics_refresh_seconds = default.metrics_refresh_seconds
        if self.notify_min_severity not in SEVERITY_LEVELS:
            self.notify_min_severity = default.notify_min_severity
        for f in fields(self):
            if isinstance(getattr(default, f.name), bool) and not isinstance(getattr(self, f.name), bool):
                setattr(self, f.name, getattr(default, f.name))
        return self


def default_settings_path() -> Path:
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "SmartPCDiag" / SETTINGS_FILE_NAME


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_settings_path()
        self.load_problem = ""

    def load(self) -> GuiSettings:
        if not self.path.exists():
            return GuiSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("the file does not contain a JSON object")
        except (OSError, ValueError) as exc:
            self.load_problem = f"GUI settings could not be read ({exc}); defaults are used."
            log.warning(self.load_problem)
            return GuiSettings()
        known = {f.name for f in fields(GuiSettings)}
        return GuiSettings(**{k: v for k, v in raw.items() if k in known}).normalised()

    def save(self, settings: GuiSettings) -> None:
        """Raises ``OSError`` if the file cannot be written; the caller shows it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(self.path, json.dumps(asdict(settings.normalised()), indent=2) + "\n")
