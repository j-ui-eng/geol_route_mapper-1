# -*- coding: utf-8 -*-
"""Arc method, plane fit, GemPy export, polyline sections and dock tools."""

import csv
import math
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import test_structure_modeler  # noqa: F401  (starts QGIS)

from osgeo import gdal, osr
from qgis.PyQt import sip

from geol_route_mapper.core.busk import busk_surface, section_curve
from geol_route_mapper.core.gempy_export import write_gempy_csv
from geol_route_mapper.core.plane_fit import fit_plane, great_circle, pole
from geol_route_mapper.core.section_projection import project_outcrops_on_path
from geol_route_mapper.core.structure_modeler import extract_path_profile
from geol_route_mapper.ui.extra_tools import CancelledError, run_with_progress
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget


def _raster(path, array):
    dataset = gdal.GetDriverByName("GTiff").Create(
        path, array.shape[1], array.shape[0], 1, gdal.GDT_Float32
    )
    dataset.SetGeoTransform((0, 10, 0, 10 * array.shape[0], 0, -10))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6676)
    dataset.SetProjection(srs.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(array)
    dataset = None
    return path


class BuskTest(unittest.TestCase):
    def test_points_on_one_circle_give_that_circle(self):
        radius = 1000.0
        angles = (math.radians(-20), math.radians(35))  # from the crest
        points = [(radius * math.sin(a), radius * math.cos(a)) for a in angles]
        u, z = section_curve(points[0], -angles[0], points[1], -angles[1])
        np.testing.assert_allclose(np.hypot(u, z), radius, rtol=1.0e-6)

    def test_surface_honours_both_outcrops(self):
        # Strike north: east dip is positive for strike 0.
        outcrops = [(0, 0, 100.0, 0.0, 10.0), (400, 50, 20.0, 0.0, 30.0)]
        x = np.array([-1.0, 0.0, 1.0, 399.0, 400.0, 401.0])
        z = busk_surface(x, np.zeros_like(x), outcrops)
        np.testing.assert_allclose([z[1], z[4]], [100.0, 20.0], atol=0.05)
        self.assertAlmostEqual((z[2] - z[0]) / 2, -math.tan(math.radians(10)), delta=0.01)
        self.assertAlmostEqual((z[5] - z[3]) / 2, -math.tan(math.radians(30)), delta=0.01)

    def test_equal_dips_on_one_plane_stay_plane(self):
        slope = math.tan(math.radians(20))
        outcrops = [(0, 0, 0.0, 0.0, 20.0), (100, 0, -100 * slope, 0.0, 20.0)]
        x = np.linspace(-50, 150, 9)
        np.testing.assert_allclose(busk_surface(x, 0 * x, outcrops), -slope * x, atol=1.0e-6)

    def test_different_strikes_are_refused(self):
        with self.assertRaises(ValueError):
            busk_surface(np.zeros(1), np.zeros(1), [(0, 0, 0, 0, 10), (100, 0, 0, 90, 10)])


class PlaneFitTest(unittest.TestCase):
    def test_recovers_attitude(self):
        for strike, dip in ((0, 30), (90, 45), (215, 10), (310, 70)):
            direction = math.radians(strike + 90)
            down = (math.sin(direction), math.cos(direction))
            points = [
                (x, y, -math.tan(math.radians(dip)) * (x * down[0] + y * down[1]))
                for x, y in ((0, 0), (100, 0), (0, 100), (70, 40))
            ]
            result = fit_plane(points)
            self.assertAlmostEqual(result["dip"], dip, places=4)
            self.assertAlmostEqual((result["strike"] - strike + 180) % 360 - 180, 0, places=4)

    def test_collinear_points_are_refused(self):
        with self.assertRaises(ValueError):
            fit_plane([(0, 0, 0), (1, 1, 1), (2, 2, 2)])

    def test_stereonet_positions(self):
        # A horizontal plane plots on the rim and its pole at the centre.
        x, y = great_circle(0, 0)
        np.testing.assert_allclose(np.hypot(x, y), 1.0, atol=1.0e-9)
        np.testing.assert_allclose(pole(0, 0), (0, 0), atol=1.0e-9)
        # North strike, east dip: the pole is to the west.
        self.assertLess(pole(0, 40)[0], 0)
        self.assertGreater(great_circle(0, 40)[0].max(), 0)


class GemPyTest(unittest.TestCase):
    def test_columns_and_dip_direction(self):
        folder = tempfile.mkdtemp()
        points, orientations, count = write_gempy_csv(
            [(1, 2, 3, 300.0, 25.0), (4, 5, 6, None, None)], folder, "tuff"
        )
        self.assertEqual(count, 1)
        with open(points, encoding="utf-8") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 2)
        with open(orientations, encoding="utf-8") as f:
            row = next(csv.DictReader(f))
        self.assertEqual((row["azimuth"], row["polarity"], row["formation"]), ("30.00", "1", "tuff"))
        with self.assertRaises(FileExistsError):
            write_gempy_csv([(1, 2, 3, None, None)], folder, "tuff")


class PathProfileTest(unittest.TestCase):
    def test_distances_follow_the_polyline(self):
        folder = tempfile.mkdtemp()
        columns = np.tile(np.arange(20, dtype=np.float32), (20, 1))
        dem = _raster(os.path.join(folder, "dem.tif"), columns)
        flat = _raster(os.path.join(folder, "s.tif"), np.full((20, 20), 5.0, np.float32))
        profile = extract_path_profile(dem, flat, [(15, 15), (155, 15), (155, 115)], 60)
        self.assertAlmostEqual(profile["distances"][-1], 240.0)
        self.assertEqual(profile["vertex_distances"], [0.0, 140.0, 240.0])
        self.assertTrue(np.all(np.diff(profile["distances"]) > 0))
        self.assertEqual(len(profile["zero_crossings"]), 1)

    def test_outcrop_goes_to_the_nearest_segment(self):
        projected = project_outcrops_on_path(
            [(102, 50, 0, None, None)], [(0, 0), (100, 0), (100, 100)], 10
        )
        self.assertEqual(len(projected), 1)
        self.assertAlmostEqual(projected[0]["distance"], 150.0)


class ProgressTest(unittest.TestCase):
    def test_result_and_errors_come_back(self):
        self.assertEqual(run_with_progress(lambda: 3, "x", delay_ms=0), 3)

        def fail():
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            run_with_progress(fail, "x")

    def test_progress_reports_percentage_and_cancels(self):
        seen = []

        def step(report):
            report(25, "step 1")
            seen.append(25)
            report(100, "done")
            return 42

        self.assertEqual(run_with_progress(step, "x", delay_ms=0), 42)
        self.assertEqual(seen, [25])

        started = threading.Event()
        cancelled_in_worker = threading.Event()

        def slow(report):
            started.set()
            for _ in range(50):
                try:
                    report(50, "working")
                except CancelledError:
                    cancelled_in_worker.set()
                    raise
                time.sleep(0.02)
            return 1

        with patch("geol_route_mapper.ui.extra_tools.QProgressDialog") as dlg_cls:
            dlg = dlg_cls.return_value
            dlg.maximum.return_value = 0
            dlg.wasCanceled.side_effect = lambda: started.is_set()
            with self.assertRaises(CancelledError):
                run_with_progress(slow, "x", delay_ms=0)
            dlg.setRange.assert_called_with(0, 100)
        self.assertTrue(cancelled_in_worker.wait(timeout=1.0))


class DockToolsTest(unittest.TestCase):
    def setUp(self):
        self.dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, self.dock)

    def test_error_row_is_selected(self):
        self.dock._highlight_error("露頭テーブル 2 行目の座標: x")
        self.assertEqual(self.dock.cv_table.currentRow(), 1)

    def test_error_field_highlighting_and_clear(self):
        self.dock._highlight_error("地層等高線の下限が上限を超えています。")
        self.assertIn("#D32F2F", self.dock.rg_min.styleSheet())
        self.assertIn("#D32F2F", self.dock.rg_max.styleSheet())
        self.dock._clear_error_highlight()
        self.assertEqual(self.dock.rg_min.styleSheet(), "")
        self.assertEqual(self.dock.rg_max.styleSheet(), "")

        self.dock._highlight_error("基準露頭の緯度・経度を入力してください。")
        self.assertIn("#D32F2F", self.dock.pl_lat.styleSheet())
        self.assertIn("#D32F2F", self.dock.pl_lon.styleSheet())

        self.dock._highlight_error("入力DEMを選択してください。")
        self.assertIn("#D32F2F", self.dock.dem_combo.styleSheet())
        self.assertEqual(self.dock.pl_lat.styleSheet(), "")

        self.dock.rg_range.fields[0].clear()
        self.assertFalse(self.dock.rg_range.apply_numbers())
        self.assertIn("#D32F2F", self.dock.rg_range.fields[0].styleSheet())

    def test_unticked_layers_are_not_exported(self):
        first, second = MagicMock(), MagicMock()
        first.id.return_value, second.id.return_value = "a", "b"
        self.dock._export_skip = {"a"}
        with patch.object(self.dock, "_export_candidates", return_value=[first, second]):
            self.assertEqual(self.dock._export_layers(), [second])

    def test_arc_method_is_offered(self):
        self.assertGreaterEqual(self.dock.cv_method_combo.findData("busk_arc"), 0)

    def test_tab1_shortcut_jumps_to_export_tab(self):
        self.dock.tabs.setCurrentIndex(0)
        self.dock.bm_to_export_btn.click()
        self.assertEqual(self.dock.tabs.currentIndex(), 2)


if __name__ == "__main__":
    unittest.main()
