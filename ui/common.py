# -*- coding: utf-8 -*-
"""Constants and small widgets shared by the three tabs."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QPushButton,
    QStackedWidget,
)
from osgeo import gdal

# Ink on paper from the active palette, so light and dark themes both work.
PRIMARY_BUTTON_STYLE = (
    "QPushButton { background-color: palette(window-text); color: palette(window);"
    " border: 1px solid palette(window-text); border-radius: 4px;"
    " padding: 8px 16px; font-weight: 600; }"
    "QPushButton:hover, QPushButton:focus { border: 1px solid palette(highlight); }"
    "QPushButton:pressed { background-color: palette(shadow); }"
    "QPushButton:disabled { background-color: palette(mid); color: palette(window); }"
)


def _style_primary(button):
    """Give a main-action button the accent style."""
    button.setStyleSheet(PRIMARY_BUTTON_STYLE)
    button.setCursor(Qt.PointingHandCursor)


COORD_LATLON = "latlon"


COORD_PROJECTED = "projected"


WGS84 = "EPSG:4326"


FROM_DEM = "（DEM から取得）"


OUTCROPS_KEY = "geol_route_mapper/profile_outcrops"


def _shrinkable(combo):
    """Let a combo box be narrower than its longest item."""
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(12)


def _value_range(path):
    """Exact minimum and maximum of a raster."""
    dataset = gdal.Open(path)
    return dataset.GetRasterBand(1).ComputeRasterMinMax(False)


def _table_rows(params):
    """Every stored outcrop; strike and dip are blank where none was entered."""
    attitudes = params.get("outcrop_attitudes") or []
    points = params.get("control_points") or []
    if not points:
        return attitudes
    known = {(a[0], a[1]): (a[3], a[4]) for a in attitudes}
    return [[x, y, z, *known.get((x, y), ("", ""))] for x, y, z in points]


def _is_float(text):
    try:
        float(text)
    except ValueError:
        return False
    return True


class _CurrentPageStack(QStackedWidget):
    """A stack that takes the size of the visible page, not of the largest one."""

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def hasHeightForWidth(self):
        return False
