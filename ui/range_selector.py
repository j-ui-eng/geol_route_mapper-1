# -*- coding: utf-8 -*-
"""Choose a processing rectangle: drag on the map, use the map view, or the whole DEM."""

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsWkbTypes,
)
from qgis.gui import QgsMapCanvas, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.utils import crs_text

WHOLE_DEM_TEXT = "DEM 全体（広い場合は範囲を絞ると高速です）"
FRAME_COLOUR = QColor(120, 120, 120, 200)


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


def _remove_band(holder):
    band, canvas = holder.pop("band", None), holder.get("canvas")
    if band is not None and canvas is not None:
        try:
            canvas.scene().removeItem(band)
        except RuntimeError:  # the canvas is already gone
            pass


class RangeSelector(QWidget):
    """``extent`` is ``(QgsRectangle, crs authid)``, or None for the whole DEM."""

    pickRequested = pyqtSignal(object)
    changed = pyqtSignal()

    def __init__(self, title, iface, crs_provider, parent=None):
        """``title`` starts the status line. ``crs_provider()`` is kept for callers."""
        super().__init__(parent)
        self.base_title = title
        self.iface = iface
        self.crs_provider = crs_provider
        self.extent = None
        self._frame = {}  # canvas and band; also used when this widget is destroyed
        self.destroyed.connect(lambda *_, h=self._frame: _remove_band(h))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        for text, slot in (
            ("地図で四角く囲む", lambda: self.pickRequested.emit(self)),
            ("今の表示範囲を使う", self.use_canvas_extent),
            ("DEM 全体に戻す", lambda: self.set_extent(None)),
        ):
            button = QPushButton(text, self)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        self.extra_row = QHBoxLayout()
        layout.addLayout(self.extra_row)
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        self._show_state()

    def use_canvas_extent(self):
        canvas = self.iface.mapCanvas()
        self.set_extent(
            (QgsRectangle(canvas.extent()), crs_text(canvas.mapSettings().destinationCrs()))
        )

    def add_action(self, text, callback):
        """Add a caller-defined button below the standard ones."""
        button = QPushButton(text, self)
        button.clicked.connect(callback)
        self.extra_row.addWidget(button)
        return button

    def _show_state(self):
        if self.extent is None:
            self.label.setText(f"{self.base_title}: {WHOLE_DEM_TEXT}")
            return
        if not QgsCoordinateReferenceSystem(self.extent[1]).isValid():
            self.label.setText(f"{self.base_title}: 指定済み")
            return
        east_west, north_south = extent_size_km(self.extent)
        self.label.setText(
            f"{self.base_title}: 指定済み（約 {east_west:.1f} km × {north_south:.1f} km）"
        )

    # -- the dotted frame on the map ---------------------------------------
    def _canvas(self):
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        return canvas if isinstance(canvas, QgsMapCanvas) else None

    def _drop_band(self):
        _remove_band(self._frame)

    def _show_frame(self):
        self._drop_band()
        canvas = self._canvas()
        if self.extent is None or canvas is None:
            return
        rect, authid = self.extent
        source = QgsCoordinateReferenceSystem(authid)
        if not source.isValid():
            return
        rect = QgsCoordinateTransform(
            source, canvas.mapSettings().destinationCrs(), QgsProject.instance()
        ).transformBoundingBox(rect)
        band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        band.setColor(FRAME_COLOUR)
        band.setFillColor(QColor(0, 0, 0, 0))
        band.setWidth(1)
        band.setLineStyle(Qt.DotLine)
        for x, y in (
            (rect.xMinimum(), rect.yMinimum()),
            (rect.xMaximum(), rect.yMinimum()),
            (rect.xMaximum(), rect.yMaximum()),
            (rect.xMinimum(), rect.yMaximum()),
        ):
            band.addPoint(QgsPointXY(x, y))
        self._frame.update(canvas=canvas, band=band)

    def set_extent(self, extent):
        self.extent = extent
        self._show_state()
        self._show_frame()
        self.changed.emit()
