# -*- coding: utf-8 -*-
"""Tests for GeolRouteMapperAPI programmatic interface."""

import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_asset_features  # noqa: E402,F401  (starts QGIS, sets sys.path)

from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402
from qgis.analysis import QgsNativeAlgorithms  # noqa: E402

from geol_route_mapper.plugin_main import GeolRouteMapperPlugin  # noqa: E402
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget  # noqa: E402


def _write_dem(path, epsg=6676):
    driver = gdal.GetDriverByName("GTiff")
    ds = driver.Create(path, 20, 20, 1, gdal.GDT_Float32)
    ds.SetGeoTransform([0.0, 10.0, 0.0, 200.0, 0.0, -10.0])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    y, x = np.mgrid[0:20, 0:20]
    elev = 100.0 + 5.0 * x + 2.0 * y
    ds.GetRasterBand(1).WriteArray(elev.astype(np.float32))
    ds.FlushCache()
    ds = None


class TestGeolRouteMapperAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()
        from processing.core.Processing import Processing

        Processing.initialize()
        if QgsApplication.processingRegistry().providerById("native") is None:
            QgsApplication.processingRegistry().addProvider(QgsNativeAlgorithms())

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.project = QgsProject.instance()
        self.project.clear()
        self.addCleanup(self.project.clear)

        self.iface = MagicMock()
        self.plugin = GeolRouteMapperPlugin(self.iface)
        self.plugin.dock_widget = GeolRouteMapperDockWidget(self.iface)
        self.addCleanup(self.plugin.dock_widget.deleteLater)
        self.api = self.plugin.api

    def test_describe_and_get_state(self):
        desc = self.api.describe()
        self.assertTrue(desc["ok"])
        self.assertIn("generate_basemap", desc["operations"])
        self.assertIn("run_planar_model", desc["operations"])
        state = self.api.get_state()
        self.assertIn("trials", state)
        self.assertIn("dem_layers", state)

    def test_set_tab_and_dem(self):
        self.assertEqual(self.api.set_tab(1)["tab"], "2. 地層モデル")
        dem_path = os.path.join(self.tmp.name, "dem.tif")
        _write_dem(dem_path)
        dem = QgsRasterLayer(dem_path, "TestDEM")
        self.assertTrue(dem.isValid())
        self.project.addMapLayer(dem)

        info = self.api.set_dem("TestDEM")["dem"]
        self.assertEqual(info["name"], "TestDEM")
        self.assertEqual(self.plugin.dock_widget.dem_combo.currentLayer().id(), dem.id())

    def test_planar_model_list_select_delete_and_export(self):
        dem_path = os.path.join(self.tmp.name, "dem.tif")
        _write_dem(dem_path)
        dem = QgsRasterLayer(dem_path, "TestDEM")
        self.project.addMapLayer(dem)

        res = self.api.run_planar_model(
            dem="TestDEM",
            model_name="ApiTest",
            x0=100.0,
            y0=100.0,
            z0=150.0,
            strike_deg=0.0,
            dip_deg=30.0,
            contour_interval=20.0,
            save_json=False,
        )
        self.assertTrue(res["ok"], res)
        group_name = res["group_name"]
        self.assertTrue(group_name.startswith("Trial_"))
        trials = self.api.list_trials()
        self.assertIn(group_name, trials["trials"])

        self.assertEqual(self.api.select_trial(group_name)["active_trial"], group_name)

        out_dir = os.path.join(self.tmp.name, "vec_out")
        os.makedirs(out_dir, exist_ok=True)
        # Ensure at least one visible vector layer exists for export
        vlyr = QgsVectorLayer("LineString?crs=EPSG:6676", "sample_line", "memory")
        self.project.addMapLayer(vlyr)
        paths = self.api.export_vector(out_dir, [vlyr], driver="GeoJSON")["paths"]
        self.assertTrue(len(paths) >= 1)

        self.assertEqual(self.api.delete_trial(group_name)["deleted"], group_name)
        trials_after = self.api.list_trials()
        self.assertNotIn(group_name, trials_after["trials"])


if __name__ == "__main__":
    unittest.main()
