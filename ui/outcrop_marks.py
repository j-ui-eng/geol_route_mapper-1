# -*- coding: utf-8 -*-
"""Map marks for the outcrops being entered: a dot, a strike bar and a dip tick, with a hover text.

One canvas item draws every mark, so nothing is added to the project. Colours follow the
``Attitudes_`` layer of a trial: one colour per unit (A blue, B green, ...), a boundary black.
"""

import math

from qgis.core import QgsPointXY

from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QEvent, QObject, QPointF, QRectF
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QToolTip

from ..core.outcrop_points import label_colour

BAR_PX = 16.0  # strike bar, centred on the point
TICK_PX = 7.0  # dip tick, towards the dip direction
HOVER_PX = 10.0


def tooltip_text(mark):
    """Hover text of one mark: label and kind, the reading as measured, the table row."""
    head = f"{mark['label'] or '（区分なし）'}　{mark['kind_text']}　{mark['row']} 行目"
    if mark["dip"] is None:
        return f"{head}\n走向・傾斜なし　標高 {mark['z']:.1f} m"
    return f"{head}\n走向 {mark['strike_text']}°　傾斜 {mark['dip']:g}°　標高 {mark['z']:.1f} m"


class OutcropMarks(QgsMapCanvasItem):
    """Draws ``marks`` (dicts with ``point`` in canvas CRS, ``kind``, ``strike`` grid azimuth or None)."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self._canvas = canvas
        self.marks = []
        self.setZValue(50)

    def set_marks(self, marks):
        self.prepareGeometryChange()
        self.marks = marks
        self.update()

    def boundingRect(self):
        return QRectF(0, 0, self._canvas.width(), self._canvas.height())

    def updatePosition(self):
        self.update()

    def pixel(self, mark):
        return self.toCanvasCoordinates(QgsPointXY(mark["point"]))

    def paint(self, painter, option=None, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        for mark in self.marks:
            self._paint_mark(painter, mark)

    def _paint_mark(self, painter, mark):
        centre = self.pixel(mark)
        colour = QColor(label_colour(mark["label"], mark["kind"]))
        if mark["strike"] is not None:
            azimuth = math.radians(mark["strike"] + self._canvas.rotation())
            along = QPointF(math.sin(azimuth), -math.cos(azimuth))
            across = QPointF(-along.y(), along.x())  # to the right of the strike: the dip side
            painter.setPen(QPen(QColor("#FFFFFF"), 4.0))
            self._draw_t(painter, centre, along, across)
            painter.setPen(QPen(colour, 2.0))
            self._draw_t(painter, centre, along, across)
        painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
        painter.setBrush(colour)
        painter.drawEllipse(centre, 3.5, 3.5)

    @staticmethod
    def _draw_t(painter, centre, along, across):
        half = BAR_PX / 2
        painter.drawLine(centre - along * half, centre + along * half)
        painter.drawLine(centre, centre + across * TICK_PX)


class MarkHover(QObject):
    """Show the hover text of the mark under the cursor (no QGIS "map tips" setting needed)."""

    def __init__(self, canvas, item):
        super().__init__(canvas)
        self._canvas, self._item = canvas, item
        canvas.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.ToolTip:
            mark = self._nearest(event.pos())
            if mark is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), tooltip_text(mark), self._canvas)
            return mark is not None
        return False

    def _nearest(self, position):
        best, best_distance = None, HOVER_PX
        for mark in self._item.marks:
            pixel = self._item.pixel(mark)
            distance = math.hypot(pixel.x() - position.x(), pixel.y() - position.y())
            if distance <= best_distance:
                best, best_distance = mark, distance
        return best

    def release(self):
        self._canvas.viewport().removeEventFilter(self)
