"""Colours, fonts and the style sheet: dark, translucent, Apple-like."""
from __future__ import annotations

from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = str(ASSETS / "logo.svg")

# Apple system colours (dark appearance).
BLUE = "#0A84FF"
GREEN = "#30D158"
RED = "#FF453A"
ORANGE = "#FF9F0A"
TEXT = "#F5F5F7"
TEXT_2 = "rgba(235, 235, 245, 0.62)"
TEXT_3 = "rgba(235, 235, 245, 0.36)"
FILL = "rgba(118, 118, 128, 0.24)"
FILL_HOVER = "rgba(118, 118, 128, 0.36)"
SEPARATOR = "rgba(84, 84, 88, 0.55)"

# Glass surfaces. Alpha < 255 lets the game show through (needs a compositor).
GLASS = (28, 28, 32, 218)
GLASS_BORDER = (255, 255, 255, 26)
CARD = "rgba(255, 255, 255, 0.055)"

FONT_FAMILIES = ["Inter", "SF Pro Display", "SF Pro Text", "Cantarell", "Noto Sans", "Ubuntu", "sans-serif"]

DURATION = 380  # ms, most transitions
FAST = 180


def font_stack() -> str:
    return ", ".join(f'"{f}"' if " " in f else f for f in FONT_FAMILIES)


QSS = f"""
* {{
    font-family: {font_stack()};
    color: {TEXT};
    font-size: 13px;
    outline: none;
}}
QWidget#page, QWidget#scrollBody {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.18); border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,0.3); }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}

QLabel#title {{ font-size: 22px; font-weight: 700; letter-spacing: -0.3px; }}
QLabel#subtitle {{ color: {TEXT_2}; font-size: 13px; }}
QLabel#section {{ color: {TEXT_2}; font-size: 11px; font-weight: 600; letter-spacing: 0.6px; padding: 0 4px; }}
QLabel#muted {{ color: {TEXT_2}; }}
QLabel#faint {{ color: {TEXT_3}; font-size: 12px; }}
QLabel#statValue {{ font-size: 26px; font-weight: 700; letter-spacing: -0.5px; }}
QLabel#statLabel {{ color: {TEXT_2}; font-size: 11px; font-weight: 500; }}
QLabel#log {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#mono {{ font-family: "JetBrains Mono", "SF Mono", "DejaVu Sans Mono", monospace; font-size: 11px; color: {TEXT_2}; }}

QFrame#card {{ background: {CARD}; border-radius: 14px; }}
QFrame#row {{ background: transparent; }}
QFrame#sep {{ background: {SEPARATOR}; max-height: 1px; min-height: 1px; margin-left: 14px; }}

QLineEdit {{
    background: {FILL}; border: 1px solid transparent; border-radius: 9px;
    padding: 6px 10px; selection-background-color: {BLUE};
}}
QLineEdit:focus {{ border: 1px solid {BLUE}; background: rgba(118,118,128,0.30); }}
QLineEdit::placeholder {{ color: {TEXT_3}; }}

QComboBox {{
    background: {FILL}; border: none; border-radius: 9px; padding: 6px 28px 6px 10px; min-width: 120px;
}}
QComboBox:hover {{ background: {FILL_HOVER}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: none; border: none; }}
QComboBox:editable {{ padding-left: 4px; }}
QComboBox QLineEdit {{ background: transparent; border: none; padding: 0 4px; }}
QComboBox QAbstractItemView {{
    background: rgb(44,44,48); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px;
    padding: 4px; selection-background-color: {BLUE};
}}

QToolTip {{ background: rgb(44,44,48); color: {TEXT}; border: 1px solid rgba(255,255,255,0.1); border-radius: 6px; padding: 4px 8px; }}
"""
