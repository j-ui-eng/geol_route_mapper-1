# -*- coding: utf-8 -*-
"""Choose a processing rectangle from one list: drag on the map, use the map view, or the whole DEM."""

import uuid

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..core import map_layers
from ..core.utils import LOG_TAG, crs_text, notify_user
from .common import _shrinkable
from .map_tools import PolygonTool, RectangleTool

WHOLE_DEM_TEXT = "DEM 全体（広い場合は範囲を絞ると高速です）"
POLYGON_NOTE = "外接四角形で処理（多角形外も出力対象）"
CHOICE_MAP = "地図で指定"
CHOICE_CANVAS = "今の表示範囲"
CHOICE_WHOLE = "全体"
# Fixed keys of the items (item data): saved with the project, so that a renamed or
# added item does not shift the saved way of setting each range.
KEY_MAP = "map"
KEY_CANVAS = "canvas"
KEY_WHOLE = "whole"


def extent_size_km(extent):
    """``(east-west, north-south)`` ground distance in km of ``(rect, authid)``."""
    rect, authid = extent
    measure = QgsDistanceArea()
    crs = QgsCoordinateReferenceSystem(authid)
    measure.setSourceCrs(crs, QgsProject.instance().transformContext())
    measure.setEllipsoid("WGS84")
    mid_x, mid_y = rect.center().x(), rect.center().y()
    width = measure.measureLine(
        QgsPointXY(rect.xMinimum(), mid_y), QgsPointXY(rect.xMaximum(), mid_y)
    )
    height = measure.measureLine(
        QgsPointXY(mid_x, rect.yMinimum()), QgsPointXY(mid_x, rect.yMaximum())
    )
    return width / 1000.0, height / 1000.0


class RangeSelector(QWidget):
    """``extent`` is ``(QgsRectangle, crs authid)``, or None for the whole DEM.

    When the range was drawn as a polygon, ``extent`` is its bounding box and
    ``polygon`` keeps ``(wkt, crs authid)``; otherwise ``polygon`` is None.

    The ways of setting the range are the items of ``choice``; each item keeps a fixed
    key as its data. The list shows how the current range was set; a range set from
    outside the list without a way (a saved range) shows no item.
    """

    pickRequested = pyqtSignal(object)
    pickCancelRequested = pyqtSignal()
    changed = pyqtSignal()

    def __init__(self, title, iface, crs_provider, parent=None):
        """``title`` starts the status line. ``crs_provider()`` is kept for callers."""
        super().__init__(parent)
        self.base_title = title
        self.iface = iface
        self.crs_provider = crs_provider
        self.extent = None
        self.polygon = None
        self.frame_key = uuid.uuid4().hex[:8]
        self._actions = {}  # item text -> what choosing it does
        self._running = None  # the item whose action runs now
        self._shown = None  # the item that set the current range
        self.default_choice = CHOICE_WHOLE  # the item shown for the whole DEM by default

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._make_choice())
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        self._show_state()
        self._show_choice(self.default_choice)

    def _make_choice(self):
        """One drop-down list, so that the ways fit a narrow dock."""
        combo = self.choice = QComboBox(self)
        _shrinkable(combo)
        combo.setToolTip("範囲の決め方を選びます。同じ項目をもう一度選ぶと、やり直せます。")
        self.add_choice(CHOICE_MAP, lambda: self.pickRequested.emit(self), key=KEY_MAP)
        self.add_choice(CHOICE_CANVAS, self.use_canvas_extent, key=KEY_CANVAS)
        self.add_choice(CHOICE_WHOLE, lambda: self.set_extent(None), key=KEY_WHOLE)
        # ``activated`` also fires when the shown item is chosen again.
        combo.activated.connect(self._on_choice)
        return combo

    def add_choice(self, text, callback, key, first=False):
        """Offer a caller-defined way of setting the range; ``first`` puts it at the top.

        ``key`` is the fixed name saved with the project; it must not change with ``text``.
        """
        self._actions[text] = callback
        self.choice.insertItem(0 if first else self.choice.count(), text, key)
        self._show_choice(self._shown)

    def set_default_choice(self, text):
        """Show ``text`` for the whole DEM when no item set the range (the start, a reset)."""
        self.default_choice = text
        if self.extent is None:
            self._show_choice(text)

    def _on_choice(self, index):
        text = self.choice.itemText(index)
        # Until the action sets a range, the list keeps showing how the range was set.
        self._show_choice(self._shown)
        if text != CHOICE_MAP:
            self.pickCancelRequested.emit()
        self._running = text
        try:
            self._actions[text]()
        finally:
            self._running = None

    @property
    def shown_choice(self):
        """The item that set the current range, or None."""
        return self._shown

    @property
    def shown_key(self):
        """The fixed key of the item that set the current range, or None (what is saved)."""
        index = self.choice.findText(self._shown) if self._shown else -1
        return self.choice.itemData(index) if index >= 0 else None

    def show_choice(self, key):
        """Show the item of ``key`` as the way the current range was set (a range read back).

        Projects of an earlier version saved the item text, so a text is also accepted.
        """
        index = self.choice.findData(key)
        if index < 0:
            index = self.choice.findText(key)
        if index >= 0:
            self._show_choice(self.choice.itemText(index))

    def _show_choice(self, text):
        index = self.choice.findText(text) if text else -1
        self.choice.setCurrentIndex(index)
        self._shown = text if index >= 0 else None

    def use_canvas_extent(self):
        canvas = self.iface.mapCanvas()
        self.set_extent(
            (QgsRectangle(canvas.extent()), crs_text(canvas.mapSettings().destinationCrs()))
        )

    def _show_state(self):
        if self.extent is None:
            self.label.setText(f"{self.base_title}: {WHOLE_DEM_TEXT}")
            return
        done = "指定済み・多角形" if self.polygon is not None else "指定済み"
        if not QgsCoordinateReferenceSystem(self.extent[1]).isValid():
            self.label.setText(f"{self.base_title}: {done}")
            return
        east_west, north_south = extent_size_km(self.extent)
        note = f"\n{POLYGON_NOTE}" if self.polygon is not None else ""
        self.label.setText(
            f"{self.base_title}: {done}（約 {east_west:.1f} km × {north_south:.1f} km）{note}"
        )

    # -- the dotted outline on the map --------------------------------------
    def _show_frame(self):
        """Keep this range in the "Target range" layer (a guide: not printed or exported)."""
        geometry = authid = None
        if self.extent is not None and QgsCoordinateReferenceSystem(self.extent[1]).isValid():
            rect, authid = self.extent
            geometry = self._polygon_geometry() or QgsGeometry.fromRect(rect)
        map_layers.sync_range(self.frame_key, self.base_title, geometry, authid)

    def _polygon_geometry(self):
        """The drawn polygon in the extent's CRS, or None."""
        if self.polygon is None:
            return None
        wkt, authid = self.polygon
        geometry = QgsGeometry.fromWkt(wkt)
        if geometry.isEmpty() or authid != self.extent[1]:
            return None
        return geometry

    def set_extent(self, extent, polygon=None, choice=None):
        """Set the range; ``polygon`` is ``(wkt, authid)`` when it was drawn as a polygon.

        ``choice`` is the list item that set it; by default the item being chosen. Without
        one, the same range set again (another DEM chosen) keeps the item shown, and a new
        whole-DEM range shows ``default_choice``.
        """
        polygon = polygon if extent is not None else None
        same = extent == self.extent and polygon == self.polygon
        choice = choice or self._running
        if choice is None and extent is None and not same:
            choice = self.default_choice
        if choice is not None or not same:
            self._show_choice(choice)
        self.extent = extent
        self.polygon = polygon
        self._show_state()
        self._show_frame()
        self.changed.emit()

    def remove_frame(self):
        """Take the outline off the map; the owner calls this before the widget goes away.

        Not done from ``destroyed``: that signal can fire during garbage collection, where
        calling back into Python crashes.
        """
        map_layers.sync_range(self.frame_key, self.base_title, None, None)

    def set_polygon(self, geometry, authid):
        """Use a drawn polygon: the range becomes its bounding box, the polygon is kept."""
        bbox = QgsRectangle(geometry.boundingBox())
        self.set_extent((bbox, authid), (geometry.asWkt(), authid))


class RectanglePickMixin:
    """Methods of the dock that make range selectors and take the rectangle dragged on the map.

    The dock keeps ``_rect_tool``, ``_rect_prev_tool`` and ``_rect_target`` (the selector
    that receives the rectangle); only one drag is active at a time. Polygon drawing
    shares these attributes, so starting either tool ends the other.
    """

    def _make_range(self, title, dem_combo, parent):
        selector = RangeSelector(
            title,
            self.iface,
            lambda: self._projected_crs(dem_combo.currentLayer()),
            parent,
        )
        selector.pickRequested.connect(self._start_rect_pick)
        selector.pickCancelRequested.connect(self._finish_rect_pick)
        dem_combo.layerChanged.connect(
            lambda *_: selector.set_extent(selector.extent, selector.polygon)
        )
        return selector

    def _remove_range_frames(self):
        for selector in self.findChildren(RangeSelector):
            selector.remove_frame()

    def _start_rect_pick(self, selector=None):
        self._end_pick()
        self._finish_rect_pick()
        self._rect_target = selector
        canvas = self.iface.mapCanvas()
        self._rect_prev_tool = canvas.mapTool()
        self._rect_tool = RectangleTool(canvas)
        self._rect_tool.selected.connect(self._on_rect_selected)
        self._rect_tool.cancelled.connect(self._finish_rect_pick)
        canvas.setMapTool(self._rect_tool)

    def _on_rect_selected(self, rect):
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self._rect_target.set_extent((QgsRectangle(rect), crs_text(crs)), choice=CHOICE_MAP)
        self._finish_rect_pick()

    def _finish_rect_pick(self):
        tool, self._rect_tool = self._rect_tool, None
        if tool is None:
            return
        canvas = self.iface.mapCanvas()
        tool.clear()
        canvas.scene().removeItem(tool.band)
        if canvas.mapTool() == tool:
            if self._rect_prev_tool is not None:
                canvas.setMapTool(self._rect_prev_tool)
            else:
                canvas.unsetMapTool(tool)

    def _start_polygon_pick(self, selector=None):
        self._end_pick()
        self._finish_rect_pick()
        self._rect_target = selector
        canvas = self.iface.mapCanvas()
        self._rect_prev_tool = canvas.mapTool()
        self._rect_tool = PolygonTool(canvas)
        self._rect_tool.selected.connect(self._on_polygon_selected)
        self._rect_tool.cancelled.connect(self._finish_polygon_pick)
        self._rect_tool.rejected.connect(self._warn_polygon)
        self._rect_tool.deactivated.connect(
            lambda tool=self._rect_tool: self._drop_replaced_tool(tool)
        )
        canvas.setMapTool(self._rect_tool)

    def _drop_replaced_tool(self, tool):
        """Forget ``tool`` when another map tool (pan, zoom, ...) takes its place."""
        if self._rect_tool is tool:
            self._rect_tool = None
            self.iface.mapCanvas().scene().removeItem(tool.band)

    def _warn_polygon(self, message):
        notify_user(self.iface, LOG_TAG, message, level=Qgis.Warning)

    def _on_polygon_selected(self, geometry):
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self._rect_target.set_polygon(QgsGeometry(geometry), crs_text(crs))
        self._finish_polygon_pick()

    def _finish_polygon_pick(self):
        self._finish_rect_pick()
