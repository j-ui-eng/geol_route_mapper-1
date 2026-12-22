# -*- coding: utf-8 -*-
"""Map tools: drag a rectangle, draw a polygon, and click to place outcrops."""

from qgis.core import QgsGeometry, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor


class RectangleTool(QgsMapTool):
    """Emit ``selected(QgsRectangle)`` in canvas CRS, or ``cancelled()``."""

    selected = pyqtSignal(object)
    cancelled = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self._start = None
        self.band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self.band.setColor(QColor(216, 27, 96, 200))
        self.band.setFillColor(QColor(216, 27, 96, 30))
        self.band.setWidth(2)
        self.setCursor(Qt.CrossCursor)

    def _rectangle_to(self, event):
        return QgsRectangle(self._start, self.toMapCoordinates(event.pos()))

    def canvasPressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._start = self.toMapCoordinates(event.pos())

    def canvasMoveEvent(self, event):
        if self._start is not None:
            self.band.setToGeometry(QgsGeometry.fromRect(self._rectangle_to(event)), None)

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.cancelled.emit()
            return
        if event.button() != Qt.LeftButton or self._start is None:
            return
        rect = self._rectangle_to(event)
        self._start = None
        if rect.width() > 0 and rect.height() > 0:
            self.selected.emit(rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()

    def clear(self):
        self._start = None
        self.band.reset(QgsWkbTypes.PolygonGeometry)

    def deactivate(self):
        self.clear()
        super().deactivate()


class PolygonTool(QgsMapTool):
    """Click vertices, double-click to finish: emit ``selected(QgsGeometry)`` in canvas CRS.

    Vertices closer than ``SNAP_PIXELS`` count as one. A shape that cannot be used emits
    ``rejected(message)``: with fewer than three vertices drawing goes on, a crossing or
    flat polygon is cleared. Right click or Esc clears the drawing and emits ``cancelled()``.
    """

    SNAP_PIXELS = 3

    selected = pyqtSignal(object)
    rejected = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.points = []
        self.band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self.band.setColor(QColor(216, 27, 96, 200))
        self.band.setFillColor(QColor(216, 27, 96, 30))
        self.band.setWidth(2)
        self.setCursor(Qt.CrossCursor)

    def _add_point(self, event):
        point = self.toMapCoordinates(event.pos())
        if not self.points or point != self.points[-1]:
            self.points.append(point)

    def _preview(self, cursor=None):
        points = list(self.points)
        if cursor is not None and (not points or cursor != points[-1]):
            points.append(cursor)
        self.band.reset(QgsWkbTypes.PolygonGeometry)
        for index, point in enumerate(points):
            self.band.addPoint(point, index == len(points) - 1)

    def _vertices(self, tolerance):
        """The clicked points without repeats (double-click, closing on the first point)."""
        vertices = []
        for point in self.points:
            if not vertices or point.distance(vertices[-1]) > tolerance:
                vertices.append(point)
        if len(vertices) > 1 and vertices[-1].distance(vertices[0]) <= tolerance:
            vertices.pop()
        return vertices

    def _finish(self):
        tolerance = self.SNAP_PIXELS * self.canvas().mapUnitsPerPixel()
        vertices = self._vertices(tolerance)
        if len(vertices) < 3:
            self.rejected.emit("多角形には3点以上が必要です。続けてクリックしてください。")
            return
        geometry = QgsGeometry.fromPolygonXY([vertices + [vertices[0]]])
        if geometry.area() <= tolerance * tolerance or not geometry.isGeosValid():
            self.clear()
            self.rejected.emit(
                "辺が交差しているか、面積がほぼ無い多角形は使えません。描き直してください。"
            )
            return
        self.selected.emit(geometry)

    def canvasPressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._add_point(event)
            self._preview()

    def canvasMoveEvent(self, event):
        if self.points:
            self._preview(self.toMapCoordinates(event.pos()))

    def canvasDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._add_point(event)
            self._finish()

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.clear()
            self.cancelled.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clear()
            self.cancelled.emit()

    def clear(self):
        self.points = []
        self.band.reset(QgsWkbTypes.PolygonGeometry)

    def deactivate(self):
        self.clear()
        super().deactivate()


class OutcropPickTool(QgsMapToolEmitPoint):
    """Click to place an outcrop. Right click or Esc ends the picking (``finished``)."""

    finished = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setCursor(Qt.CrossCursor)

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.finished.emit()
            return
        super().canvasReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.finished.emit()
