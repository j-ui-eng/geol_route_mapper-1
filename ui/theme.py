# -*- coding: utf-8 -*-
"""One stylesheet for the dock: neutral, hairline borders, one radius, 8 px rhythm.

Colours come from the active Qt palette, so the QGIS light and dark themes both work.
Hierarchy is carried by tone (text vs. mid-tone text) and weight up to 600, not by hue.
Hue is kept for data (map colours) and errors only.
"""

from qgis.PyQt.QtCore import Qt

UNIT = 8  # px; every padding, margin and gap is a multiple of this (4 px for dense controls)
RADIUS = 4  # px; the only corner radius
HAIRLINE = "1px solid palette(mid)"

PRIMARY_BUTTON_NAME = "primaryButton"
HELP_NAME = "helpButton"
HELP_SIZE = 28  # px; a square
HINT_NAME = "hint"
STATUS_NAME = "statusBar"

DOCK_STYLE = f"""
QTabWidget::pane {{
    border: {HAIRLINE};
    border-radius: {RADIUS}px;
    top: -1px;
}}
QTabBar::tab {{
    padding: {UNIT // 2}px {UNIT}px;
    border: 1px solid transparent;
    border-bottom: none;
    color: palette(placeholder-text);
}}
QTabBar::tab:selected {{
    color: palette(window-text);
    font-weight: 600;
    border: {HAIRLINE};
    border-bottom: none;
    border-top-left-radius: {RADIUS}px;
    border-top-right-radius: {RADIUS}px;
    background: palette(window);
}}
QTabBar::tab:hover:!selected {{
    color: palette(window-text);
}}
QGroupBox {{
    border: {HAIRLINE};
    border-radius: {RADIUS}px;
    margin-top: {UNIT * 2}px;
    padding: {UNIT}px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: {UNIT}px;
    padding: 0 {UNIT // 2}px;
    font-weight: 600;
}}
QPushButton {{
    border: {HAIRLINE};
    border-radius: {RADIUS}px;
    padding: {UNIT // 2}px {UNIT * 2}px;
    background: palette(button);
}}
QPushButton:hover {{
    border-color: palette(window-text);
}}
QPushButton:focus {{
    border-color: palette(highlight);
}}
QPushButton:disabled {{
    color: palette(placeholder-text);
}}
QPushButton:checked {{
    border-color: palette(window-text);
    font-weight: 600;
}}
QPushButton#{PRIMARY_BUTTON_NAME} {{
    background: palette(window-text);
    color: palette(window);
    border-color: palette(window-text);
    font-weight: 600;
    padding: {UNIT}px {UNIT * 2}px;
}}
QPushButton#{PRIMARY_BUTTON_NAME}:hover, QPushButton#{PRIMARY_BUTTON_NAME}:focus {{
    border-color: palette(highlight);
}}
QPushButton#{PRIMARY_BUTTON_NAME}:disabled {{
    background: palette(mid);
    color: palette(window);
}}
QPushButton#{HELP_NAME} {{
    padding: 0;
    font-weight: 600;
}}
QLabel#{HINT_NAME} {{
    color: palette(placeholder-text);
}}
QLabel#{STATUS_NAME} {{
    border: {HAIRLINE};
    border-radius: {RADIUS}px;
    padding: {UNIT // 2}px {UNIT}px;
}}
QTableView {{
    border: {HAIRLINE};
    border-radius: {RADIUS}px;
    gridline-color: palette(midlight);
}}
QHeaderView::section {{
    border: none;
    border-bottom: {HAIRLINE};
    padding: {UNIT // 2}px {UNIT}px;
    font-weight: 600;
}}
"""


def apply_theme(root):
    """Style the dock and everything inside it."""
    root.setStyleSheet(DOCK_STYLE)


def mark_primary(button):
    """Make ``button`` the main action of its tab (solid ink on paper)."""
    button.setObjectName(PRIMARY_BUTTON_NAME)
    button.setCursor(Qt.PointingHandCursor)


def mark_hint(label):
    """Secondary text: same size, muted tone."""
    label.setObjectName(HINT_NAME)
    label.setWordWrap(True)


def mark_status(label):
    """A one-line state box with a hairline border."""
    label.setObjectName(STATUS_NAME)


def mark_help(button, tooltip):
    """Turn ``button`` into a small square ``?`` that opens a how-to."""
    button.setText("?")
    button.setObjectName(HELP_NAME)
    button.setFixedSize(HELP_SIZE, HELP_SIZE)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.PointingHandCursor)
