# -*- coding: utf-8 -*-
"""Latitude/longitude input (T-035) and trial numbering (T-033)."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_patch import patch_ui  # noqa: E402
import test_asset_features as base  # noqa: E402  (starts QGIS, sets sys.path)

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402

from geol_route_mapper.core import structure_modeler as sm  # noqa: E402
from geol_route_mapper.core import trials as trials_mod  # noqa: E402
from geol_route_mapper.core.coordinates import (  # noqa: E402
    parse_angle,
    parse_latlon,
    split_pair,
)


class TestParsing(unittest.TestCase):
    def test_angles(self):
        expected = 36 + 14 / 60 + 17 / 3600
        for text in ("36°14′17″", "36度14分17秒", "36 14 17", "北緯36°14'17\"", "36°14′17″N"):
            self.assertAlmostEqual(parse_angle(text), expected, places=9, msg=text)
        self.assertEqual(parse_angle("137.972"), 137.972)
        self.assertEqual(parse_angle("-33.5"), -33.5)
        self.assertEqual(parse_angle("33.5S"), -33.5)
        for text in ("", "abc", "36 70", "1 2 3 4", "36.5NE"):
            with self.assertRaises(ValueError, msg=text):
                parse_angle(text)

    def test_pairs_and_ranges(self):
        self.assertEqual(split_pair("36.2381, 137.9720"), ("36.2381", "137.9720"))
        self.assertIsNone(split_pair("36.2381"))
        with self.assertRaisesRegex(ValueError, "逆"):
            parse_latlon("137.9", "36.2")
        with self.assertRaisesRegex(ValueError, "範囲外"):
            parse_latlon("27905.5", "-43205.5")


class TestTrialNumber(unittest.TestCase):
    def test_continues_after_files_and_groups(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.assertEqual(trials_mod.next_trial_index(os.path.join(folder, "missing")), 1)
        open(os.path.join(folder, "trial_03.json"), "w").close()
        self.assertEqual(trials_mod.next_trial_index(folder), 4)
        self.assertEqual(trials_mod.next_trial_index(folder, ["Trial_07_a", "Basemap"]), 8)


class TestDockLatLon(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()  # other tests leave Trial_* groups behind
        self.tmp = tempfile.mkdtemp()
        # Registered first, so it runs last: the project lets go of the DEM before this.
        # Other test modules borrow this setUp.
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        path = os.path.join(self.tmp, "dem.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 100, 100, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((-44000, 10, 0, 28500, 0, -10))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(6676)
        ds.SetProjection(srs.ExportToWkt())
        band = ds.GetRasterBand(1)
        data = band.ReadAsArray()
        data[:] = [[900 + col for col in range(100)]] * 100
        band.WriteArray(data)
        ds = None
        self.dem = QgsRasterLayer(path, "dem6676")
        QgsProject.instance().addMapLayer(self.dem)
        self.addCleanup(QgsProject.instance().clear)

    def test_latlon_input_run_switch_and_failed_run(self):
        from qgis.gui import QgsMapCanvas
        from qgis.PyQt.QtWidgets import QTableWidgetItem

        from geol_route_mapper.ui import main_dock

        iface = MagicMock()
        iface.mapCanvas.return_value = QgsMapCanvas()
        dock = main_dock.GeolRouteMapperDockWidget(iface)
        dock.st_dem_combo.setLayer(self.dem)
        dock.st_radio_planar.setChecked(True)
        trials = os.path.join(self.tmp, "trials")
        os.makedirs(trials)
        open(os.path.join(trials, "trial_05.json"), "w").close()
        messages = []

        with patch_ui("notify_user", lambda *a, **k: messages.append(a[2])
        ), patch_ui("default_trials_dir", lambda: trials):
            lat, lon = dock._xy_to_latlon(-43500, 28000, self.dem.crs())
            # A run without coordinates fails and must not consume a number.
            dock._on_run_structure_model()
            self.assertIn("平面の基準にする露頭", messages[-1])

            dock.cv_table.setItem(0, 0, QTableWidgetItem(f"{lat:.7f}, {lon:.7f}"))
            dock._split_table_pair(dock.cv_table.item(0, 0))
            dock.cv_table.setItem(0, 2, QTableWidgetItem("950"))
            dock.cv_table.setItem(0, 3, QTableWidgetItem("30"))
            dock.cv_table.setItem(0, 4, QTableWidgetItem("40"))
            dock._refresh_reference()
            dock._on_run_structure_model()
            self.assertIn("Trial_06_", messages[-1])
            data = trials_mod.load_trial_json(os.path.join(trials, "trial_06.json"))
            self.assertAlmostEqual(data["params"]["x0"], -43500, delta=0.05)
            self.assertAlmostEqual(data["params"]["y0"], 28000, delta=0.05)
            self.assertAlmostEqual(data["params"]["origin_latlon"][0], lat, places=6)

            # A pasted pair fills both cells; switching converts the values.
            dock.cv_table.setItem(0, 0, QTableWidgetItem(f"{lat:.7f}, {lon:.7f}"))
            dock.cv_table.setItem(0, 2, QTableWidgetItem("950"))
            self.assertAlmostEqual(dock._read_curved_rows()[0][0][0], -43500, delta=0.05)
            dock.st_coord_mode.setCurrentIndex(1)
            self.assertAlmostEqual(float(dock._cell(0, 0)), -43500, delta=0.05)
            self.assertAlmostEqual(float(dock._cell(0, 1)), 28000, delta=0.05)
            dock.st_coord_mode.setCurrentIndex(0)
            self.assertAlmostEqual(float(dock._cell(0, 0)), lat, places=6)

            # Invalid input blocks the switch instead of relabelling the values.
            dock.cv_table.setItem(0, 0, QTableWidgetItem("abc"))
            dock.st_coord_mode.setCurrentIndex(1)
            self.assertEqual(dock.st_coord_mode.currentIndex(), 0)

            # A JSON without latitude/longitude (old format) still loads.
            del data["params"]["origin_latlon"]
            dock._apply_trial_data_to_ui(data)
            self.assertAlmostEqual(float(dock._cell(0, 0)), lat, places=6)


class TestSharedSetUpCleanup(unittest.TestCase):
    def test_the_folder_of_the_shared_set_up_is_removed(self):
        class Borrower(unittest.TestCase):
            setUp = TestDockLatLon.setUp

            def runTest(self):
                pass

        borrower = Borrower()
        result = borrower.run()
        self.assertTrue(result.wasSuccessful(), result.errors)
        self.assertFalse(os.path.exists(borrower.tmp))


if __name__ == "__main__":
    unittest.main()
