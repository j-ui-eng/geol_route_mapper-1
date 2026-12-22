# -*- coding: utf-8 -*-
"""Processing ranges drawn as a polygon on the map."""

import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_coordinates_and_trials as coords  # noqa: E402  (starts QGIS)

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle  # noqa: E402

POLYGON = QgsGeometry.fromPolygonXY(
    [[QgsPointXY(-43800, 27700), QgsPointXY(-43500, 27750), QgsPointXY(-43600, 28000),
      QgsPointXY(-43800, 27700)]]
)


class TestPolygonRange(unittest.TestCase):
    setUp = coords.TestDockLatLon.setUp  # X -44000..-43000, Y 27500..28500

    def _dock(self):
        from qgis.gui import QgsMapCanvas

        from geol_route_mapper.ui import main_dock

        canvas = QgsMapCanvas()
        canvas.setDestinationCrs(self.dem.crs())
        iface = MagicMock()
        iface.mapCanvas.return_value = canvas
        dock = main_dock.GeolRouteMapperDockWidget(iface)
        for combo in (dock.bm_dem_combo, dock.st_dem_combo, dock.ex_mb_dem_combo):
            combo.setLayer(self.dem)
        return main_dock, dock

    def test_polygon_button_sets_bounding_box_and_keeps_polygon(self):
        from qgis.PyQt.QtWidgets import QPushButton

        from geol_route_mapper.core.utils import crs_text
        from geol_route_mapper.ui.map_tools import PolygonTool

        _, dock = self._dock()
        box = dock.bm_range
        texts = [b.text() for b in box.findChildren(QPushButton)]
        self.assertEqual(texts[:4], ["地図で指定", "今の表示範囲", "全体", "多角形で指定"])
        self.assertIsNone(box.polygon)

        canvas = dock.iface.mapCanvas()
        dock._start_polygon_pick(box)
        self.assertIsInstance(dock._rect_tool, PolygonTool)
        self.assertIs(canvas.mapTool(), dock._rect_tool)
        dock._on_polygon_selected(POLYGON)
        self.assertIsNone(dock._rect_tool)

        authid = crs_text(canvas.mapSettings().destinationCrs())
        self.assertEqual(box.extent, (QgsRectangle(-43800, 27700, -43500, 28000), authid))
        wkt, polygon_authid = box.polygon
        self.assertEqual(polygon_authid, authid)
        self.assertTrue(QgsGeometry.fromWkt(wkt).equals(POLYGON))
        self.assertEqual(
            box.label.text(), "対象範囲: 指定済み・多角形（約 0.3 km × 0.3 km）"
        )
        self.assertIsNotNone(box._frame.get("band"))

        # Changing the DEM keeps the polygon.
        dock.bm_dem_combo.layerChanged.emit(self.dem)
        self.assertIsNotNone(box.polygon)

        # Any other way of choosing the range forgets the polygon.
        box.set_extent(None)
        self.assertIsNone(box.polygon)
        self.assertIn("DEM 全体", box.label.text())

        dock._start_polygon_pick(box)
        dock._on_polygon_selected(POLYGON)
        self.assertIsNotNone(box.polygon)
        dock._start_rect_pick(box)
        dock._on_rect_selected(QgsRectangle(-43900, 27600, -43700, 27800))
        self.assertIsNone(box.polygon)
        self.assertEqual(box.label.text(), "対象範囲: 指定済み（約 0.2 km × 0.2 km）")

        dock._start_polygon_pick(box)
        dock._on_polygon_selected(POLYGON)
        canvas.setExtent(QgsRectangle(-44000, 27500, -42000, 28500))
        box.use_canvas_extent()
        self.assertIsNone(box.polygon)

    def test_cancelled_polygon_pick_leaves_the_range_alone(self):
        _, dock = self._dock()
        dock._start_polygon_pick(dock.ex_range)
        dock._rect_tool.cancelled.emit()
        self.assertIsNone(dock._rect_tool)
        self.assertIsNone(dock.ex_range.extent)
        self.assertIsNone(dock.ex_range.polygon)


class TestPolygonTool(unittest.TestCase):
    setUp = coords.TestDockLatLon.setUp

    def _tool(self):
        from qgis.gui import QgsMapCanvas

        from geol_route_mapper.ui.map_tools import PolygonTool

        canvas = QgsMapCanvas()
        canvas.resize(400, 400)
        canvas.setDestinationCrs(self.dem.crs())
        canvas.setExtent(QgsRectangle(-44000, 27500, -43000, 28500))
        tool = PolygonTool(canvas)
        canvas.setMapTool(tool)
        got, cancelled = [], []
        tool.selected.connect(got.append)
        tool.cancelled.connect(lambda: cancelled.append(True))
        self._keep = canvas
        return canvas, tool, got, cancelled

    @staticmethod
    def _mouse(canvas, kind, x, y, button=None):
        from qgis.gui import QgsMapMouseEvent
        from qgis.PyQt.QtCore import QEvent, QPoint, Qt

        button = Qt.LeftButton if button is None else button
        kinds = {
            "press": QEvent.MouseButtonPress,
            "release": QEvent.MouseButtonRelease,
            "double": QEvent.MouseButtonDblClick,
            "move": QEvent.MouseMove,
        }
        return QgsMapMouseEvent(canvas, kinds[kind], QPoint(x, y), button, button)

    def _click(self, canvas, tool, x, y):
        tool.canvasPressEvent(self._mouse(canvas, "press", x, y))
        tool.canvasReleaseEvent(self._mouse(canvas, "release", x, y))

    def test_clicks_and_double_click_emit_the_polygon(self):
        canvas, tool, got, cancelled = self._tool()
        pixels = [(50, 50), (300, 80), (200, 300)]
        for x, y in pixels:
            self._click(canvas, tool, x, y)
        tool.canvasMoveEvent(self._mouse(canvas, "move", 120, 200))
        tool.canvasDoubleClickEvent(self._mouse(canvas, "double", *pixels[-1]))
        self.assertEqual(len(got), 1)
        self.assertEqual(cancelled, [])
        transform = canvas.getCoordinateTransform()
        expected = [transform.toMapCoordinates(x, y) for x, y in pixels]
        ring = got[0].asPolygon()[0]
        self.assertEqual(len(ring), 4)  # closed ring of three vertices
        for point, want in zip(ring, expected + [expected[0]]):
            self.assertAlmostEqual(point.x(), want.x(), places=6)
            self.assertAlmostEqual(point.y(), want.y(), places=6)

    def test_fewer_than_three_vertices_emit_nothing(self):
        canvas, tool, got, cancelled = self._tool()
        self._click(canvas, tool, 50, 50)
        tool.canvasDoubleClickEvent(self._mouse(canvas, "double", 300, 80))
        self.assertEqual(got, [])
        self.assertEqual(cancelled, [])
        self.assertEqual(len(tool.points), 2)  # drawing goes on

    def test_escape_and_right_click_clear_and_cancel(self):
        from qgis.PyQt.QtCore import QEvent, Qt
        from qgis.PyQt.QtGui import QKeyEvent

        canvas, tool, got, cancelled = self._tool()
        self._click(canvas, tool, 50, 50)
        self._click(canvas, tool, 300, 80)
        tool.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertEqual(tool.points, [])
        self.assertEqual(cancelled, [True])

        self._click(canvas, tool, 50, 50)
        tool.canvasReleaseEvent(self._mouse(canvas, "release", 60, 60, Qt.RightButton))
        self.assertEqual(tool.points, [])
        self.assertEqual(cancelled, [True, True])
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
