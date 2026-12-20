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
from qgis.core import QgsProject
from qgis.PyQt import sip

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
        self.dock._highlight_error("平面の基準にする露頭がありません。")
        self.assertIn("#D32F2F", self.dock.pl_reference.styleSheet())

        self.dock._highlight_error("入力DEMを選択してください。")
        self.assertIn("#D32F2F", self.dock.dem_combo.styleSheet())
        self.assertEqual(self.dock.pl_reference.styleSheet(), "")

    def test_only_ticked_layers_are_exported(self):
        from qgis.core import QgsVectorLayer
        from qgis.PyQt.QtCore import Qt

        project = QgsProject.instance()
        project.clear()
        first = QgsVectorLayer("Point?crs=EPSG:4326", "first", "memory")
        second = QgsVectorLayer("Point?crs=EPSG:4326", "second", "memory")
        project.addMapLayers([first, second])
        trial = project.layerTreeRoot().addGroup("Trial_01_Fold")
        third = QgsVectorLayer("Point?crs=EPSG:4326", "third", "memory")
        project.addMapLayer(third, False)
        trial.addLayer(third)
        self.dock._refresh_export_list()
        self.assertEqual(self.dock._export_layers(), [])  # nothing is implied
        listing = self.dock.ex_layer_list
        self.assertEqual(listing.count(), 3)
        for i in range(listing.count()):
            if listing.item(i).text() == "[ベクタ] second":
                listing.item(i).setCheckState(Qt.Checked)
        self.assertEqual([l.name() for l in self.dock._export_layers()], ["second"])
        self.dock._check_export_groups(("Trial_",))
        self.assertEqual([l.name() for l in self.dock._export_layers()], ["third"])
        self.dock._check_export_groups(())
        self.assertEqual(self.dock._export_layers(), [])
        project.clear()

    def test_tab1_has_no_export_shortcut_and_a_small_help_button(self):
        self.assertFalse(hasattr(self.dock, "bm_to_export_btn"))
        button = self.dock.bm_guide_btn
        self.assertEqual(button.text(), "?")
        self.assertEqual((button.width(), button.height()), (28, 28))
        self.assertEqual(button.toolTip(), "使い方 / DEM の追加手順")
        self.assertEqual(button.accessibleName(), "使い方 / DEM の追加手順")

        self.dock.bm_contour_interval.setValue(25.0)
        self.dock.st_sync_interval_btn.click()
        self.assertEqual(self.dock.st_contour_interval.value(), 25.0)

    def test_outcrop_table_reads_rows_and_imports(self):
        from qgis.PyQt.QtWidgets import QTableWidgetItem
        from geol_route_mapper.core.outcrop_import import guess_fields

        guessed = guess_fields(["elevation", "strike", "dip"])
        self.assertEqual(guessed["elevation"], "elevation")
        self.assertNotIn("role", guessed)

        self.dock.st_coord_mode.setCurrentIndex(1)  # projected
        self.dock.cv_table.setItem(0, 0, QTableWidgetItem("100"))
        self.dock.cv_table.setItem(0, 1, QTableWidgetItem("200"))
        self.dock.cv_table.setItem(0, 2, QTableWidgetItem("500"))
        self.dock.cv_table.setItem(0, 3, QTableWidgetItem("30"))
        self.dock.cv_table.setItem(0, 4, QTableWidgetItem("40"))

        self.dock.cv_table.setItem(1, 0, QTableWidgetItem("300"))
        self.dock.cv_table.setItem(1, 1, QTableWidgetItem("400"))
        self.dock.cv_table.setItem(1, 2, QTableWidgetItem("600"))
        self.dock.cv_table.setItem(1, 3, QTableWidgetItem("45"))
        self.dock.cv_table.setItem(1, 4, QTableWidgetItem("25"))

        pts, atts, recs = self.dock._read_table_records(require_attitudes=True)
        self.assertEqual(len(pts), 2)
        self.dock._refresh_reference()
        self.assertEqual(self.dock._planar_reference(), (100.0, 200.0, 500.0, 30.0, 40.0))

        self.dock._set_row_enabled(0, False)
        pts2, _ = self.dock._read_curved_rows(require_attitudes=True)
        self.assertEqual(len(pts2), 1)

        with patch.object(
            self.dock,
            "_read_and_fill",
            side_effect=lambda *_: self.dock._put_outcrops(
                [(100.0, 200.0, 500.0, 30.0, 40.0)],
                self.dock._model_crs() or QgsProject.instance().crs(),
                [],
            ),
        ), patch.object(self.dock, "_ask_replace", return_value=True):
            layer = MagicMock()
            layer.selectedFeatures.return_value = [MagicMock()]
            dem_mock = MagicMock()
            dem_mock.crs.return_value = QgsProject.instance().crs()
            self.dock.st_dem_combo = MagicMock()
            self.dock.st_dem_combo.currentLayer.return_value = dem_mock
            self.dock.im_layer = MagicMock()
            self.dock.im_layer.currentLayer.return_value = layer
            self.dock._clear_table()
            self.dock._on_import_data()
            self.assertEqual(float(self.dock._cell(0, 2)), 500.0)



if __name__ == "__main__":
    unittest.main()
