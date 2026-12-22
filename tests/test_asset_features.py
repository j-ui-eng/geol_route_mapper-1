# -*- coding: utf-8 -*-
"""Tests for the features ported from the asset scripts."""

import math
import os
import shutil
import tempfile
import unittest
from ui_patch import patch_ui  # noqa: E402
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
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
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

        from geol_route_mapper.core import trials as trials_mod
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
        dock.st_radio_planar.setChecked(True)
        trials = os.path.join(self.tmp, "trials")
        errors = []

        def record(_iface, _title, message, level=None, duration=None):
            errors.append((level, message))

        def run():
            errors.clear()
            dock._on_run_structure_model()
            self.assertTrue(errors and "作成・保存" in errors[-1][1], errors)
            name = sorted(os.listdir(trials))[-1]
            return trials_mod.load_trial_json(os.path.join(trials, name))

        def layers_of(data):
            group = project.layerTreeRoot().findGroup(data["group_name"])
            return {n.layer().name().split("_Trial")[0]: n.layer() for n in group.findLayers()}

        with patch_ui("notify_user", record), patch_ui("default_trials_dir", lambda: trials
        ):
            # Planar model via a reference row in the outcrop table.
            dock.st_coord_mode.setCurrentIndex(1)
            dock._append_row({0: "500", 1: "500", 2: "280", 3: "90", 4: "20"})
            dock._refresh_reference()
            data = run()
            layers = layers_of(data)
            self.assertEqual(len(layers), 3, layers)
            for name, layer in layers.items():
                self.assertGreater(layer.featureCount(), 0, name)

            # Reload restores the settings.
            dock._apply_trial_data_to_ui(data, table_policy="append")
            dock._execute_structure_trial(dem, data, save_json=False)

            # Import from points, then both new curved methods.
            points = self._point_layer(
                [(300, 500, 280.0, "N90E", "20S"), (700, 520, 270.0, "EW 30S", "")]
            )
            project.addMapLayer(points)
            points.selectAll()
            dock.im_source.setCurrentIndex(0)
            dock.im_layer.setLayer(points)
            dock.im_convention.setCurrentIndex(2)
            with patch("geol_route_mapper.ui.data_import_box.ImportDialog.exec_", return_value=1), patch.object(
                dock, "_ask_replace", return_value=True
            ):
                dock._on_import_data()
            self.assertEqual(dock._read_curved_rows(True)[1][1][3:], (90.0, 30.0))
            dock.st_radio_curved.setChecked(True)
            from qgis.PyQt.QtWidgets import QTableWidgetItem as Item

            dock.cv_table.setItem(0, 7, Item("A/B"))  # a boundary that also has an attitude
            dock.cv_table.setItem(1, 7, Item("A"))
            data = run()
            self.assertEqual(data["mode"], "boundary")
            self.assertEqual(data["params"]["target_boundary"], "A/B")
            self.assertEqual(len(data["params"]["outcrops"]), 2)
            dock._apply_trial_data_to_ui(data, table_policy="append")
            self.assertEqual(dock._table_count(), 2)  # reloading does not duplicate rows
            self.assertEqual(dock.bd_target.currentText(), "A/B")
            dock._execute_structure_trial(dem, data, save_json=False)

            # A combined notation typed into the strike column only.
            from qgis.PyQt.QtWidgets import QTableWidgetItem

            dock.cv_table.setItem(0, 3, QTableWidgetItem("N30E 50W"))
            dock.cv_table.setItem(0, 4, QTableWidgetItem(""))
            self.assertEqual(dock._read_curved_rows(True)[1][0][3:], (210.0, 50.0))

            # Rectangle tool restores the previous state.
            dock._start_rect_pick(dock.bm_range)
            dock._on_rect_selected(QgsRectangle(0, 0, 10, 10))
            self.assertIsNone(dock._rect_tool)
            self.assertIsNotNone(dock.bm_range.extent)


if __name__ == "__main__":
    unittest.main()
