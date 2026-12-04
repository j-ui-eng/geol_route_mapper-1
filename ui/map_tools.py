# -*- coding: utf-8 -*-
"""Drag-a-rectangle map tool."""

from qgis.core import QgsGeometry, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand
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
