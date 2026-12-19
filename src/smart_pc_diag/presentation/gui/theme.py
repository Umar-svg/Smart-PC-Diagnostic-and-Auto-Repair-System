"""Colours and the Qt style sheet (QSS) for the dark and light themes.

The look follows Windows 11: a calm neutral background, slightly raised
"cards" with rounded corners and thin borders, one accent colour, and Segoe
UI Variable where Windows has it. Severity colours were chosen so text on the
card background meets the 4.5:1 contrast ratio (NFR-USA-004), and every
severity is always written as a word too, never shown by colour alone.
"""
from __future__ import annotations

from dataclasses import dataclass

FONT_FAMILY = '"Segoe UI Variable Text", "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif'


@dataclass(frozen=True)
class Palette:
    name: str
    window: str
    sidebar: str
    card: str
    card_hover: str
    raised: str          # inputs, table headers
    border: str
    text: str
    text_muted: str
    text_faint: str
    accent: str
    accent_hover: str
    accent_text: str     # text on an accent-coloured button
    critical: str
    warning: str
    info: str
    success: str
    critical_bg: str
    warning_bg: str
    info_bg: str
    success_bg: str
    neutral_bg: str
    chart_grid: str


DARK = Palette(
    name="dark", window="#202020", sidebar="#1a1a1a", card="#2b2b2b", card_hover="#323232",
    raised="#383838", border="#3b3b3b", text="#f3f3f3", text_muted="#c5c5c5", text_faint="#a6a6a6",
    accent="#60cdff", accent_hover="#7ad6ff", accent_text="#002438",
    critical="#ff99a4", warning="#fcd27a", info="#8fd8ff", success="#8fdb83",
    critical_bg="#4a2328", warning_bg="#43361a", info_bg="#1d3a4a", success_bg="#233d22",
    neutral_bg="#3a3a3a", chart_grid="#3a3a3a",
)

LIGHT = Palette(
    name="light", window="#f3f3f3", sidebar="#ebebeb", card="#ffffff", card_hover="#f7f7f7",
    raised="#f5f5f5", border="#e2e2e2", text="#1b1b1b", text_muted="#4c4c4c", text_faint="#646464",
    accent="#005fb8", accent_hover="#1a6fc0", accent_text="#ffffff",
    critical="#b3001b", warning="#8a5300", info="#00578f", success="#0f7b0f",
    critical_bg="#fde7e9", warning_bg="#fff4ce", info_bg="#e0f0fb", success_bg="#dff6dd",
    neutral_bg="#ececec", chart_grid="#e6e6e6",
)

THEMES = {"dark": DARK, "light": LIGHT}


def palette(name: str) -> Palette:
    return THEMES.get(name, DARK)


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 2.1 contrast ratio of two ``#rrggbb`` colours (1.0 to 21.0)."""
    def luminance(color: str) -> float:
        rgb = [int(color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def severity_colors(p: Palette, severity: str) -> tuple[str, str]:
    """(text colour, background colour) for a severity or status word."""
    key = severity.lower()
    if key in ("critical", "fix failed", "undo failed", "failed", "high", "error", "rolled back",
               "failed, rolled back"):
        return p.critical, p.critical_bg
    if key in ("warning", "medium", "incomplete", "in progress", "cancelled", "running"):
        return p.warning, p.warning_bg
    if key in ("info", "low", "open", "undone"):
        return p.info, p.info_bg
    if key in ("fixed", "completed", "success", "applied", "good", "passed"):
        return p.success, p.success_bg
    return p.text_muted, p.neutral_bg


def stylesheet(p: Palette, images: dict[str, str] | None = None) -> str:
    images = images or {}
    check = f"image: url({images['check']});" if "check" in images else ""
    arrow = (f"image: url({images['chevron-down']}); width: 12px; height: 12px;"
             if "chevron-down" in images else "")
    dot = f"image: url({images['dot']});" if "dot" in images else ""
    return f"""
* {{ font-family: {FONT_FAMILY}; font-size: 10pt; color: {p.text}; }}
QMainWindow, QWidget#Root, QStackedWidget, QScrollArea, QWidget#Page {{ background: {p.window}; }}
QScrollArea {{ border: none; }}
QToolTip {{ background: {p.raised}; color: {p.text}; border: 1px solid {p.border};
           padding: 6px 8px; border-radius: 6px; }}

/* ---- sidebar ---------------------------------------------------------- */
QWidget#Sidebar {{ background: {p.sidebar}; border-right: 1px solid {p.border}; }}
QLabel#AppName {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#AppTagline {{ color: {p.text_faint}; font-size: 8.5pt; }}
QPushButton#NavButton {{ text-align: left; padding: 9px 12px; border: none; border-radius: 6px;
                        background: transparent; color: {p.text_muted}; font-size: 10pt; }}
QPushButton#NavButton:hover {{ background: {p.card_hover}; color: {p.text}; }}
QPushButton#NavButton:checked {{ background: {p.card}; color: {p.text}; font-weight: 600; }}
QLabel#SidebarFoot {{ color: {p.text_faint}; font-size: 8.5pt; }}

/* ---- header ----------------------------------------------------------- */
QWidget#Header {{ background: {p.window}; border-bottom: 1px solid {p.border}; }}
QLabel#PageTitle {{ font-size: 17pt; font-weight: 600; }}
QLabel#PageDescription {{ color: {p.text_muted}; }}
QLabel#StatusText {{ color: {p.text_muted}; font-size: 9pt; }}
QToolButton#HeaderButton {{ border: none; border-radius: 6px; padding: 6px; background: transparent; }}
QToolButton#HeaderButton:hover {{ background: {p.card_hover}; }}
QToolButton#HeaderButton::menu-indicator {{ image: none; width: 0; }}
QLabel#Avatar {{ background: {p.accent}; color: {p.accent_text}; border-radius: 15px;
                font-weight: 700; font-size: 9pt; }}
QLabel#ProfileName {{ font-weight: 600; font-size: 9.5pt; }}
QLabel#ProfileRole {{ color: {p.text_faint}; font-size: 8.5pt; }}
QLabel#CountBubble {{ background: {p.critical}; color: {p.window}; border-radius: 8px;
                     font-size: 7.5pt; font-weight: 700; padding: 0 4px; }}

/* ---- cards & text ----------------------------------------------------- */
QFrame#Card {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 8px; }}
QFrame#Card[clickable="true"]:hover {{ background: {p.card_hover}; }}
QFrame#InsetCard {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: 6px; }}
QFrame#OptionCard {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: 8px; }}
QFrame#OptionCard:hover {{ border-color: {p.text_faint}; }}
QFrame#OptionCard[selected="true"] {{ border: 2px solid {p.accent}; }}
QLabel#CardTitle {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#Caption {{ color: {p.text_faint}; font-size: 9pt; }}
QLabel#Muted {{ color: {p.text_muted}; }}
QLabel#BigNumber {{ font-size: 22pt; font-weight: 600; }}
QLabel#HugeNumber {{ font-size: 30pt; font-weight: 600; }}
QLabel#SectionTitle {{ font-size: 12pt; font-weight: 600; }}
QLabel#Mono {{ font-family: "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace; font-size: 9pt;
              color: {p.text_muted}; }}
QFrame#Divider {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#Banner {{ border-radius: 6px; border: 1px solid {p.border}; }}

/* ---- buttons ---------------------------------------------------------- */
QPushButton {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: 6px;
              padding: 6px 14px; min-height: 20px; }}
QPushButton:hover {{ background: {p.card_hover}; }}
QPushButton:pressed {{ background: {p.card}; color: {p.text_muted}; }}
QPushButton:disabled {{ color: {p.text_faint}; background: {p.card}; }}
QPushButton#Primary {{ background: {p.accent}; color: {p.accent_text}; border: 1px solid {p.accent};
                      font-weight: 600; }}
QPushButton#Primary:hover {{ background: {p.accent_hover}; }}
QPushButton#Primary:disabled {{ background: {p.neutral_bg}; color: {p.text_faint};
                               border-color: {p.border}; }}
QPushButton#Danger {{ background: {p.critical_bg}; color: {p.critical}; border: 1px solid {p.critical_bg};
                     font-weight: 600; }}
QPushButton#Danger:hover {{ border-color: {p.critical}; }}
QPushButton#Link {{ background: transparent; border: none; color: {p.accent}; padding: 2px 4px; }}
QPushButton#Link:hover {{ text-decoration: underline; }}

/* ---- inputs ----------------------------------------------------------- */
QLineEdit, QComboBox, QSpinBox {{ background: {p.raised}; border: 1px solid {p.border};
    border-bottom: 1px solid {p.text_faint}; border-radius: 6px; padding: 5px 8px; min-height: 20px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-bottom: 2px solid {p.accent}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ {arrow} }}
QComboBox QAbstractItemView {{ background: {p.card}; border: 1px solid {p.border};
    selection-background-color: {p.card_hover}; selection-color: {p.text}; outline: none; padding: 4px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {p.text_faint};
                       background: {p.raised}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; {check} }}
QCheckBox::indicator:disabled {{ background: {p.neutral_bg}; border-color: {p.border}; }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 18px; height: 18px; border-radius: 10px; border: 1px solid {p.text_faint};
                          background: {p.raised}; }}
QRadioButton::indicator:hover {{ border-color: {p.text_muted}; }}
QRadioButton::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; {dot} }}

/* ---- tables ----------------------------------------------------------- */
QTableView {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 8px;
             gridline-color: transparent; selection-background-color: {p.card_hover};
             selection-color: {p.text}; alternate-background-color: {p.card}; outline: none; }}
QTableView::item {{ padding: 6px 8px; border-bottom: 1px solid {p.border}; }}
QTableView::item:selected {{ background: {p.raised}; }}
QHeaderView::section {{ background: {p.card}; color: {p.text_faint}; border: none;
    border-bottom: 1px solid {p.border}; padding: 8px; font-size: 9pt; font-weight: 600; }}
QTableCornerButton::section {{ background: {p.card}; border: none; }}

/* ---- progress, scroll bars, tabs, menus -------------------------------- */
QProgressBar {{ background: {p.raised}; border: none; border-radius: 3px; height: 6px;
               max-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.border}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p.text_faint}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.border}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 7px 14px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p.card_hover}; }}
QMenu::item:disabled {{ color: {p.text_faint}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 6px; }}
QDialog {{ background: {p.window}; }}
QPlainTextEdit#PreviewText {{ font-family: "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace;
                             font-size: 9pt; color: {p.text_muted}; }}
QTextBrowser, QPlainTextEdit {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: 6px;
                               padding: 8px; }}
QSplitter::handle {{ background: transparent; width: 12px; }}
"""
