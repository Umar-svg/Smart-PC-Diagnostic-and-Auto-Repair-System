"""Keeps the current theme and re-colours icons when it changes.

Widgets ask ``theme()`` for colours when they paint. Buttons and labels that
show an icon register it with ``set_icon``; when the theme switches every
registered icon is redrawn in the new colour, so no page has to rebuild.
"""
from __future__ import annotations

import logging
import tempfile
import weakref
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from .. import icons
from ..theme import DARK, Palette, palette, stylesheet

log = logging.getLogger(__name__)

# Qt style sheets can only draw a tick or an arrow from an image file, so the
# few indicator images are written as small SVG files next to each other in
# the temp folder when the theme is applied (no files need to be shipped).
_INDICATORS = {
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
}


def write_indicator_images(p: Palette) -> dict[str, str]:
    folder = Path(tempfile.gettempdir()) / "SmartPCDiag-ui"
    paths: dict[str, str] = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, color in (("check", p.accent_text), ("chevron-down", p.text_muted)):
            path = folder / f"{name}-{color.lstrip('#')}.svg"
            if not path.exists():
                path.write_text(icons.svg_markup_from_shape(_INDICATORS[name], color, 2.5), encoding="utf-8")
            paths[name] = path.as_posix()
        dot = folder / f"dot-{p.accent_text.lstrip('#')}.svg"
        if not dot.exists():
            dot.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
                           'viewBox="0 0 24 24">'
                           f'<circle cx="12" cy="12" r="5" fill="{p.accent_text}"/></svg>', encoding="utf-8")
        paths["dot"] = dot.as_posix()
    except OSError as exc:      # without images the boxes still work, just without a tick mark
        log.warning("Indicator images could not be written: %s", exc)
    return paths


ROLES = ("text", "muted", "faint", "accent", "accent_text", "critical", "warning", "info", "success")


def role_color(p: Palette, role: str) -> str:
    return {"text": p.text, "muted": p.text_muted, "faint": p.text_faint, "accent": p.accent,
            "accent_text": p.accent_text, "critical": p.critical, "warning": p.warning,
            "info": p.info, "success": p.success}.get(role, role)


class ThemeManager(QObject):
    changed = Signal(object)    # Palette

    def __init__(self) -> None:
        super().__init__()
        self.palette: Palette = DARK
        self._icons: "weakref.WeakKeyDictionary[object, tuple[str, str, int]]" = weakref.WeakKeyDictionary()

    def apply(self, name: str) -> None:
        self.palette = palette(name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(stylesheet(self.palette, write_indicator_images(self.palette)))
        for widget, (icon_name, role, size) in list(self._icons.items()):
            self._paint(widget, icon_name, role, size)
        self.changed.emit(self.palette)

    def set_icon(self, widget: QAbstractButton | QLabel, icon_name: str, role: str = "muted",
                 size: int = 18) -> None:
        self._icons[widget] = (icon_name, role, size)
        self._paint(widget, icon_name, role, size)

    def _paint(self, widget, icon_name: str, role: str, size: int) -> None:
        color = role_color(self.palette, role)
        if isinstance(widget, QLabel):
            widget.setPixmap(icons.pixmap(icon_name, color, size))
        else:
            widget.setIcon(icons.icon(icon_name, color, size))
            widget.setIconSize(icons.icon_size(size))


_MANAGER: ThemeManager | None = None


def manager() -> ThemeManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = ThemeManager()
    return _MANAGER


def theme() -> Palette:
    return manager().palette


def set_icon(widget, icon_name: str, role: str = "muted", size: int = 18) -> None:
    manager().set_icon(widget, icon_name, role, size)
