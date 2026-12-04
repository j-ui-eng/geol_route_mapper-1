# -*- coding: utf-8 -*-
"""Tests for the features ported from the asset scripts."""

import math
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

# Reuses the QGIS bootstrap and synthetic DEM of the main structure tests.
try:
    from test_structure_modeler import _create_v_valley_dem
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem

from processing.core.Processing import Processing
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)

from geol_route_mapper.core import interpolation as ip
from geol_route_mapper.core.attitude import (
    CONVENTION_SIGNED,
    from_signed_dip,
    parse_attitude,
    parse_japanese_attitude,
)
from geol_route_mapper.core.outcrop_import import guess_fields, read_outcrops


class TestAttitude(unittest.TestCase):
    def test_japanese_notation(self):
        cases = {
            "N30E 50W": (210, 50),
            "N30E 50E": (30, 50),
            "N30W 50E": (330, 50),
            "N30W 50W": (150, 50),
            "NS 50E": (0, 50),
            "NS 50W": (180, 50),
            "EW 50S": (90, 50),
            "EW 50N": (270, 50),
            "n30°e, 50°nw": (210, 50),
            "Ｎ３０Ｅ５０Ｗ": (210, 50),
            "N-S 20 E": (0, 20),
            "水平": (0, 0),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_japanese_attitude(text), expected)

    def test_ambiguous_or_broken_notation_is_rejected(self):
        for text in ("NS 50N", "EW 50E", "N30E 50", "N30E 50NE", "N95E 10W", "N30E 90W", "abc"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_japanese_attitude(text)

    def test_conventions(self):
        self.assertEqual(from_signed_dip(30, -50), (210, 50))
        self.assertEqual(from_signed_dip(-30, 50), (330, 50))
        self.assertEqual(parse_attitude("-30", "-50", CONVENTION_SIGNED), (150, 50))
        self.assertEqual(parse_attitude("210", "50"), (210, 50))
        self.assertEqual(parse_attitude("N30E", "50W"), (210, 50))
        self.assertEqual(parse_attitude("N30E 50W", ""), (210, 50))
        with self.assertRaises(ValueError):
            parse_attitude("-30", "50")

    def test_signed_conversion_matches_asset_gradient(self):
        for strike, dip in ((30, 40), (30, -40), (-60, 25), (-90, -10), (0, 0)):
            s = math.radians(strike)
            sign = 1.0 if dip > 0 else -1.0
            slope = math.tan(math.radians(abs(dip)))
            expected = (-sign * slope * math.cos(s), sign * slope * math.sin(s))
            np.testing.assert_allclose(
                ip.gradient(*from_signed_dip(strike, dip)), expected, atol=1e-12
            )


def _numeric_gradient(fn, x, y, h=1e-3):
    return (
        (fn(x + h, y) - fn(x - h, y)) / (2 * h),
        (fn(x, y + h) - fn(x, y - h)) / (2 * h),
    )


A = (100.0, 200.0, 300.0, 30.0, 35.0)
B = (600.0, 450.0, 340.0, 200.0, 20.0)


class TestInterpolation(unittest.TestCase):
    def test_validation(self):
        with self.assertRaises(ValueError):
            ip.check_no_duplicates([(0, 0), (1, 0), (0, 1), (1, 0)])
        for pts in ([(0, 0), (1, 1), (2, 2)], [(0, 0), (1000, 0), (2000, 0.1)]):
            with self.assertRaises(ValueError):
                ip.check_not_collinear(pts)
        ip.check_not_collinear([(0, 0), (1, 0), (0, 1)])

    def test_two_point_keeps_both_attitudes_for_every_alpha(self):
        for alpha in (0.1, 1.0 / 3.0, 0.6):
            fn = lambda x, y: ip.two_point_surface(x, y, [A, B], alpha)
            for o in (A, B):
                self.assertAlmostEqual(float(fn(o[0], o[1])), o[2], places=6)
                np.testing.assert_allclose(
                    _numeric_gradient(fn, o[0], o[1], 1e-4), ip.gradient(o[3], o[4]), atol=1e-2
                )
        x, y = np.linspace(0, 700, 50), np.linspace(100, 600, 50)
        np.testing.assert_allclose(
            ip.two_point_surface(x, y, [A, B]), ip.two_point_surface(x, y, [B, A])
        )
        self.assertGreater(
            np.abs(
                ip.two_point_surface(x, y, [A, B], 0.1) - ip.two_point_surface(x, y, [A, B], 0.6)
            ).max(),
            1.0,
        )

    def test_two_point_default_alpha_equals_cubic_hermite(self):
        # Anticline along X: midpoint height is (m0 - m1) / 8.
        west = (0.0, 0.0, 0.0, 180.0, 30.0)
        east = (100.0, 0.0, 0.0, 0.0, 30.0)
        mid = float(ip.two_point_surface(50.0, 0.0, [west, east]))
        self.assertAlmostEqual(mid, 200.0 * math.tan(math.radians(30)) / 8.0, places=6)

    def test_two_point_requires_two(self):
        with self.assertRaises(ValueError):
            ip.two_point_surface(0.0, 0.0, [A])

    def _planar_outcrops(self, positions, strike=40.0, dip=25.0):
        gx, gy = ip.gradient(strike, dip)
        return [(x, y, 500.0 + gx * x + gy * y, strike, dip) for x, y in positions]

    def test_rbf_matches_data_for_each_sigma(self):
        outcrops = [A, B, (300.0, 700.0, 310.0, 100.0, 15.0), (800.0, 100.0, 280.0, 300.0, 40.0)]
        for sigma in (0.3, 1.0, 1.5):
            with self.subTest(sigma=sigma):
                fn = ip.fit_hermite_rbf(outcrops, sigma)
                for o in outcrops:
                    self.assertAlmostEqual(float(fn(o[0], o[1])), o[2], delta=0.1)
                    np.testing.assert_allclose(
                        _numeric_gradient(fn, o[0], o[1]), ip.gradient(o[3], o[4]), atol=1e-2
                    )

    def test_rbf_reproduces_a_plane_far_away_and_shifts_with_elevation(self):
        for positions in ([(0, 0)], [(0, 0), (100, 100), (200, 200)]):
            outcrops = self._planar_outcrops(positions)
            fn = ip.fit_hermite_rbf(outcrops)
            gx, gy = ip.gradient(40.0, 25.0)
            self.assertAlmostEqual(
                float(fn(5000.0, -3000.0)), 500.0 + gx * 5000 - gy * 3000, delta=0.5
            )
        fn = ip.fit_hermite_rbf([A, B])
        raised = ip.fit_hermite_rbf([(o[0], o[1], o[2] + 1000, o[3], o[4]) for o in (A, B)])
        self.assertAlmostEqual(float(raised(333.0, 444.0)), float(fn(333.0, 444.0)) + 1000, places=4)

    def test_line_surface(self):
        # Straight N-S line, strike 0 (dips East) at 45 deg: 1 m down per metre east.
        line = [(0.0, 0.0), (0.0, 100.0)]
        z = ip.line_surface(np.array([10.0, -10.0, 0.0]), np.array([50.0, 50.0, 500.0]),
                            line, 100.0, 0.0, 45.0)
        np.testing.assert_allclose(z[:2], [90.0, 110.0])
        self.assertTrue(np.isnan(z[2]))
        with self.assertRaises(ValueError):
            ip.line_surface(0.0, 0.0, [(0, 0), (0, 10), (1, 5)], 0.0, 0.0, 45.0)


class TestImportAndDock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()
        Processing.initialize()
        from qgis.analysis import QgsNativeAlgorithms

        if QgsApplication.processingRegistry().providerById("native") is None:
            QgsApplication.processingRegistry().addProvider(QgsNativeAlgorithms())
        cls.tmp = tempfile.mkdtemp(prefix="geol_asset_")
        cls.dem_path = os.path.join(cls.tmp, "dem.tif")
        _create_v_valley_dem(cls.dem_path)

    def _point_layer(self, rows, fields="elevation:double&field=strike:string&field=dip:string"):
        layer = QgsVectorLayer(f"Point?crs=EPSG:32654&field={fields}", "pts", "memory")
        features = []
        for x, y, *values in rows:
            feat = QgsFeature(layer.fields())
            feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
            feat.setAttributes(values)
            features.append(feat)
        layer.dataProvider().addFeatures(features)
        return layer

    def test_read_outcrops(self):
        layer = self._point_layer(
            [(1, 2, 100.0, "30", "-50"), (3, 4, 110.0, "x", "1"), (5, 6, None, "0", "10")]
        )
        fields = guess_fields([f.name() for f in layer.fields()])
        outcrops, skipped = read_outcrops(
            layer, layer.getFeatures(), QgsCoordinateReferenceSystem("EPSG:32654"),
            fields, CONVENTION_SIGNED,
        )
        self.assertEqual(outcrops, [(1.0, 2.0, 100.0, 210.0, 50.0)])
        self.assertEqual(len(skipped), 2)

    def test_dock_runs_every_new_option_and_reloads(self):
        from qgis.gui import QgsMapCanvas

        from geol_route_mapper.core import structure_modeler as sm
        from geol_route_mapper.ui import main_dock

        project = QgsProject.instance()
        dem = QgsRasterLayer(self.dem_path, "dem")
        project.addMapLayer(dem)
        canvas = QgsMapCanvas()
        canvas.setDestinationCrs(dem.crs())
        iface = MagicMock()
        iface.mapCanvas.return_value = canvas
        dock = main_dock.GeolRouteMapperDockWidget(iface)
        dock.st_dem_combo.setLayer(dem)
        dock.st_coord_mode.setCurrentIndex(1)  # DEM coordinates
        trials = os.path.join(self.tmp, "trials")
        errors = []

        def record(_iface, _title, message, level=None, duration=None):
            errors.append((level, message))

        def run():
            errors.clear()
            dock._on_run_structure_model()
            self.assertTrue(errors and "作成・保存" in errors[-1][1], errors)
            name = sorted(os.listdir(trials))[-1]
            return sm.load_trial_json(os.path.join(trials, name))

        def layers_of(data):
            group = project.layerTreeRoot().findGroup(data["group_name"])
            return {n.layer().name().split("_Trial")[0]: n.layer() for n in group.findLayers()}

        with patch.object(main_dock, "notify_user", record), patch.object(
            main_dock, "default_trials_dir", lambda: trials
        ):
            # Planar model with range, elevation limits and intersection points.
            dock.pl_attitude.setText("EW 20S")
            dock._apply_planar_notation()
            self.assertEqual((dock.pl_strike.value(), dock.pl_dip.value()), (90.0, 20.0))
            dock.pl_x0.setValue(500)
            dock.pl_y0.setValue(500)
            dock.pl_z0.setValue(280)
            dock._set_extent((QgsRectangle(200, 200, 800, 800), "EPSG:32654"))
            dock.rg_min_check.setChecked(True)
            dock.rg_min.setValue(250)
            dock.rg_max_check.setChecked(True)
            dock.rg_max.setValue(350)
            dock.rg_points.setChecked(True)
            data = run()
            layers = layers_of(data)
            self.assertEqual(len(layers), 3, layers)
            for name, layer in layers.items():
                self.assertGreater(layer.featureCount(), 0, name)
                extent = layer.extent()
                self.assertGreaterEqual(extent.xMinimum(), 199.9, name)
                self.assertLessEqual(extent.xMaximum(), 800.1, name)
            contours = next(v for k, v in layers.items() if k.startswith("Stratum"))
            levels = [f["STRAT_ELEV"] for f in contours.getFeatures()]
            self.assertTrue(levels and 250 <= min(levels) and max(levels) <= 350, levels)

            # Reload restores the settings.
            dock._set_extent(None)
            dock.rg_points.setChecked(False)
            dock._apply_trial_data_to_ui(data)
            self.assertIsNotNone(dock._extent)
            self.assertTrue(dock.rg_points.isChecked())
            dock._execute_structure_trial(dem, data, save_json=False)
            dock._set_extent(None)
            for check in (dock.rg_min_check, dock.rg_max_check, dock.rg_points):
                check.setChecked(False)

            # Drawn line.
            dock._set_line([[100.0, 500.0], [500.0, 540.0], [900.0, 500.0]], "EPSG:32654")
            data = run()
            self.assertEqual(len(data["params"]["line_xy"]), 3)
            dock._set_line(None, None)

            # Import from points, then both new curved methods.
            points = self._point_layer(
                [(300, 500, 280.0, "N90E", "20S"), (700, 520, 270.0, "EW 30S", "")]
            )
            project.addMapLayer(points)
            points.selectAll()
            dock.cv_import_layer.setLayer(points)
            dock.cv_convention.setCurrentIndex(2)
            dock._on_import_outcrops()
            self.assertEqual(dock._read_curved_rows(True)[1][1][3:], (90.0, 30.0))
            dock.st_radio_curved.setChecked(True)
            for method, key, value in (
                ("two_point_hermite", "alpha", 0.5),
                ("hermite_rbf", "rbf_sigma", 1.5),
            ):
                index = next(
                    i for i in range(dock.cv_method_combo.count())
                    if dock.cv_method_combo.itemText(i).startswith(method)
                )
                dock.cv_method_combo.setCurrentIndex(index)
                (dock.cv_alpha if key == "alpha" else dock.cv_sigma).setValue(value)
                data = run()
                self.assertEqual(data["params"][key], value)
                dock._apply_trial_data_to_ui(data)
                dock._execute_structure_trial(dem, data, save_json=False)

            # A combined notation typed into the strike column only.
            from qgis.PyQt.QtWidgets import QTableWidgetItem

            dock.cv_table.setItem(0, 3, QTableWidgetItem("N30E 50W"))
            dock.cv_table.setItem(0, 4, QTableWidgetItem(""))
            self.assertEqual(dock._read_curved_rows(True)[1][0][3:], (210.0, 50.0))

            # Rectangle tool restores the previous state.
            dock._start_rect_pick()
            dock._on_rect_selected(QgsRectangle(0, 0, 10, 10))
            self.assertIsNone(dock._rect_tool)
            self.assertIsNotNone(dock._extent)


if __name__ == "__main__":
    unittest.main()
