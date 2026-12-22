# -*- coding: utf-8 -*-
"""Title block and geological legend in a panel to the right of each printed map.

The panel follows the convention for geological maps: the legend is outside the map frame,
units run from youngest (top) to oldest, and line symbols follow as their own group.
"""

import math

from qgis.core import (
    QgsFillSymbol,
    QgsLayoutItemLabel,
    QgsLayoutItemPolyline,
    QgsLayoutItemShape,
    QgsLineSymbol,
    QgsProject,
)
from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPolygonF

from .geol_polygons import LAYER_PREFIX
from .layer_select import visible_layers

PANEL_MM = 58.0  # taken from the map frame's width, including the gap for latitude labels
GAP_MM = 12.0
DEFAULT_TITLE = "地質図"
BOX_W, BOX_H, ROW_MM = 10.0, 6.0, 8.0
FONT = "Yu Gothic"


def _drawn(project, layers):
    return list(layers) if layers is not None else visible_layers(project)


def has_geology(project, layers=None):
    """True when unit polygons are among the layers the map draws."""
    return any(layer.name().startswith(LAYER_PREFIX) for layer in _drawn(project, layers))


def panel_width(project=None, layers=None, title=None, legend=None):
    """Width in mm taken for the panel: 0 with no title and no legend.

    ``legend=None`` follows the layers: on when unit polygons are drawn.
    """
    project = project or QgsProject.instance()
    wanted = has_geology(project, layers) if legend is None else bool(legend)
    return PANEL_MM if wanted or title else 0.0


def legend_entries(project=None, layers=None):
    """``{"units": [(label, colour)], "lines": [kind], "attitude": bool}`` of the drawn layers.

    ``kind`` is ``contact``, ``unconformity`` or ``fault``. Units keep the order of the
    polygon layer's categories (youngest first).
    """
    project = project or QgsProject.instance()
    units, lines, attitude = {}, set(), False
    for layer in _drawn(project, layers):
        name = layer.name()
        if name.startswith(LAYER_PREFIX):
            # a person may have restyled the layer: only a categorised one lists its units
            for category in getattr(layer.renderer(), "categories", list)():
                units.setdefault(str(category.value()), category.symbol().color().name())
        elif name.startswith("Fault_"):
            lines.add("fault")
        elif name.startswith("Geologic_Boundary"):
            lines.add("unconformity" if _is_wave(layer) else "contact")
        elif name.startswith(("Attitudes_", "Outcrops_")):
            attitude = True
    order = ("contact", "unconformity", "fault")
    return {"units": list(units.items()), "lines": [k for k in order if k in lines], "attitude": attitude}


def _is_wave(layer):
    renderer = layer.renderer()
    symbol = renderer.symbol() if hasattr(renderer, "symbol") else None
    return bool(symbol) and symbol.symbolLayer(0).layerType() == "GeometryGenerator"


LINE_STYLES = {  # kind: (label, colour, width mm, wave height mm)
    "contact": ("地層境界（整合）", "#111111", 0.3, 0.0),
    "unconformity": ("不整合", "#111111", 0.45, 0.55),
    "fault": ("断層", "#2A0A3D", 1.2, 0.0),
}


def add_panel(layout, index, page_size, margin, title, subtitle, scale, entries):
    """The title block and legend of page ``index``, at the right edge of the page."""
    width = PANEL_MM - GAP_MM
    left = page_size[0] - margin - width
    y = margin
    heading = title or DEFAULT_TITLE
    y = _label(layout, index, left, y, width, _text_height(heading, 14, width), heading, 14, bold=True)
    if subtitle:
        y = _label(layout, index, left, y, width, _text_height(subtitle, 9, width), subtitle, 9)
    y = _label(layout, index, left, y, width, 6.0, f"縮尺 1:{scale:,}", 9) + 3.0
    if entries is None:
        return
    bottom = page_size[1] - margin
    if entries["units"]:
        y = _label(layout, index, left, y, width, 6.0, "地層（上が新しい）", 9, bold=True) + 1.0
        name_w = width - BOX_W - 3.0
        # the line symbols below the units keep their room however long the column is
        limit = bottom - 2.0 - ROW_MM * (len(entries["lines"]) + bool(entries["attitude"]))
        for number, (label, colour) in enumerate(entries["units"]):
            height = max(BOX_H, _text_height(label, 9, name_w))
            last = number == len(entries["units"]) - 1
            if y + height + (0.0 if last else ROW_MM) > limit:  # say so instead of dropping silently
                left_out = len(entries["units"]) - number
                y = _label(layout, index, left, y, width, BOX_H, f"ほか {left_out} 層は欄に入りません", 8) + 2.0
                break
            _unit_box(layout, index, left, y, label, colour)
            _label(layout, index, left + BOX_W + 3.0, y, name_w, height, label, 9)
            y += height + (ROW_MM - BOX_H)
    y += 2.0
    for kind in entries["lines"]:
        if y + BOX_H > bottom:
            return
        text, colour, line_width, wave = LINE_STYLES[kind]
        _line(layout, index, _wave_points(left, y + BOX_H / 2, BOX_W, wave), colour, line_width)
        _label(layout, index, left + BOX_W + 3.0, y, width - BOX_W - 3.0, BOX_H, text, 9)
        y += ROW_MM
    if entries["attitude"] and y + BOX_H <= bottom:
        middle = y + 2.0
        _line(layout, index, [(left + 1.0, middle), (left + 9.0, middle)], "#000000", 0.5)
        _line(layout, index, [(left + 5.0, middle), (left + 5.0, middle + 2.5)], "#000000", 0.5)
        _label(layout, index, left + BOX_W + 3.0, y, width - BOX_W - 3.0, BOX_H, "走向・傾斜", 9)


def _text_width(text, size):
    """Width in mm on one line: full-width characters take the point size, others about 0.6 of it."""
    em = size * 0.3528
    return sum(em if ord(c) > 0x2E7F else em * 0.6 for c in text)


def _text_height(text, size, width):
    """Height in mm of a label that may wrap."""
    em = size * 0.3528
    lines = max(math.ceil(_text_width(text, size) / (width - 4.0)), 1)
    return lines * em * 1.5 + 2.0


def _wave_points(left, middle, width, height):
    if not height:
        return [(left, middle), (left + width, middle)]
    steps = 40
    return [
        (left + width * i / steps, middle + height * math.sin(2 * math.pi * (width * i / steps) / 3.0))
        for i in range(steps + 1)
    ]


def _position(layout, index, x, y):
    from qgis.core import QgsLayoutPoint, QgsUnitTypes

    point = QgsLayoutPoint(x, y, QgsUnitTypes.LayoutMillimeters)
    return layout.pageCollection().pagePositionToLayoutPosition(index, point)


def _place(layout, item, index, x, y, w, h):
    from qgis.core import QgsLayoutPoint, QgsLayoutSize, QgsUnitTypes

    mm = QgsUnitTypes.LayoutMillimeters
    point = _position(layout, index, x, y)
    item.attemptMove(QgsLayoutPoint(point.x(), point.y(), mm))
    item.attemptResize(QgsLayoutSize(w, h, mm))
    layout.addLayoutItem(item)


def _label(layout, index, x, y, w, h, text, size, bold=False, align=Qt.AlignLeft):
    """A label; returns the y below it."""
    item = QgsLayoutItemLabel(layout)
    item.setText(text)
    font = QFont(FONT, size)
    font.setBold(bold)
    item.setFont(font)
    item.setFontColor(QColor("#111111"))
    item.setHAlign(align)
    item.setVAlign(Qt.AlignVCenter)
    _place(layout, item, index, x, y, w, h)
    return y + h


def _unit_box(layout, index, x, y, label, colour):
    box = QgsLayoutItemShape(layout)
    box.setShapeType(QgsLayoutItemShape.Rectangle)
    box.setSymbol(QgsFillSymbol.createSimple({"color": colour, "outline_color": "#111111", "outline_width": "0.2"}))
    _place(layout, box, index, x, y, BOX_W, BOX_H)
    if _text_width(label, 8) <= BOX_W - 1.0:  # a long name is only written beside the box
        _label(layout, index, x, y, BOX_W, BOX_H, label, 8, align=Qt.AlignHCenter)


def _line(layout, index, points, colour, width):
    polygon = QPolygonF()
    for x, y in points:
        point = _position(layout, index, x, y)
        polygon.append(QPointF(point.x(), point.y()))
    item = QgsLayoutItemPolyline(polygon, layout)
    item.setSymbol(QgsLineSymbol.createSimple({"color": colour, "width": str(width)}))
    layout.addLayoutItem(item)
