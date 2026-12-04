# -*- coding: utf-8 -*-
"""Method choices, row attitude input, and road source credit."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import MagicMock

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer
from qgis.PyQt import sip

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core.attitude import parse_attitude
from geol_route_mapper.core.exporter import export_layers_to_vector
from geol_route_mapper.core.road_credit import (
    credits_of,
    set_credit,
    write_mbtiles_attribution,
)
from geol_route_mapper.ui.field_inputs import method_problem
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget


class TestTableInput(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self.dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, self.dock)

    def enabled(self, method):
        combo = self.dock.cv_method_combo
        return combo.model().item(combo.findData(method)).isEnabled()

    def test_methods_follow_the_number_of_outcrops(self):
        self.dock.st_radio_curved.setChecked(True)
        self.assertTrue(self.enabled("thin_plate"))  # nothing entered yet
        self.dock._paste_rows("36.25\t138.01\t924\n36.26\t138.02\t930")
        self.assertTrue(self.enabled("two_point_hermite"))
        self.assertFalse(self.enabled("thin_plate"))
        self.dock._paste_rows("36.25\t138.01\t924\n" * 3)
        self.assertFalse(self.enabled("two_point_hermite"))
        self.assertTrue(method_problem("two_point_hermite", 3))

    def test_default_model_name_follows_the_mode(self):
        self.dock.st_model_name.setCurrentText("Monoclinic")
        self.dock.st_radio_curved.setChecked(True)
        self.assertEqual(self.dock.st_model_name.currentText(), "Fold")
        self.dock.st_model_name.setCurrentText("MyBed")
        self.dock.st_radio_planar.setChecked(True)
        self.assertEqual(self.dock.st_model_name.currentText(), "MyBed")

    def test_pull_downs_write_a_row_that_reads_back(self):
        dock = self.dock
        for angle, side, direction, dip, expected in (
            (30.0, "E", "NW", 50.0, (210.0, 50.0)),
            (0.0, "E", "W", 20.0, (180.0, 20.0)),
            (90.0, "E", "N", 10.0, (270.0, 10.0)),
        ):
            dock.cv_table.setCurrentCell(1, 0)
            dock.tbl_angle.setValue(angle)
            dock.tbl_side.setCurrentText(side)
            dock.tbl_dir.setCurrentText(direction)
            dock.tbl_dip.setValue(dip)
            dock._apply_row_attitude()
            self.assertEqual(parse_attitude(dock._cell(1, 3), dock._cell(1, 4)), expected)
            self.assertIn("2 行目", dock.tbl_converted.text())


class TestRoadCredit(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_credit_reaches_vector_and_mbtiles_exports(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:4326", "Roads_GSI", "memory")
        feature = QgsFeature()
        feature.setGeometry(
            QgsGeometry.fromPolylineXY([QgsPointXY(138.0, 36.0), QgsPointXY(138.1, 36.1)])
        )
        layer.dataProvider().addFeatures([feature])
        set_credit(layer)
        path = export_layers_to_vector([layer], self.folder)[0]
        with open(path, encoding="utf-8") as handle:
            self.assertIn("国土地理院ベクトルタイル提供実験", handle.read())

        tiles = os.path.join(self.folder, "t.mbtiles")
        with closing(sqlite3.connect(tiles)) as database, database:
            database.execute("CREATE TABLE metadata (name text, value text)")
        write_mbtiles_attribution(tiles, credits_of([layer, layer]))
        with closing(sqlite3.connect(tiles)) as database:
            rows = database.execute("SELECT value FROM metadata").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIn("国土地理院", rows[0][0])


if __name__ == "__main__":
    unittest.main()
