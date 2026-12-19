# -*- coding: utf-8 -*-
"""DEM NoData fill."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_asset_features  # noqa: E402,F401  (starts QGIS and Processing)

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsRasterLayer  # noqa: E402

from geol_route_mapper.core import dem  # noqa: E402


def _write_dem(path, array, nodata=-9999.0):
    ds = gdal.GetDriverByName("GTiff").Create(
        path, array.shape[1], array.shape[0], 1, gdal.GDT_Float32
    )
    ds.SetGeoTransform((500000, 10, 0, 3900000, 0, -10))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    if nodata is not None:
        band.SetNoDataValue(nodata)
    band.WriteArray(array)
    ds.FlushCache()
    ds = None


class FillNodataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from processing.core.Processing import Processing
        from qgis.core import QgsApplication

        Processing.initialize()
        registry = QgsApplication.processingRegistry()
        if registry.providerById("gdal") is None:
            from processing.algs.gdal.GdalAlgorithmProvider import GdalAlgorithmProvider

            registry.addProvider(GdalAlgorithmProvider())

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        yy, xx = np.mgrid[0:30, 0:30]
        self.array = (100.0 + xx * 2.0 + yy).astype(np.float32)

    def _layer(self, array, nodata=-9999.0):
        path = os.path.join(self.tmp, "src.tif")
        _write_dem(path, array, nodata)
        layer = QgsRasterLayer(path, "src")
        self.assertTrue(layer.isValid())
        return layer

    def test_holes_are_filled(self):
        holed = self.array.copy()
        holed[10:14, 10:14] = -9999.0
        out = dem.fill_nodata(self._layer(holed), distance=10, output_dir=self.tmp)
        result = gdal.Open(out.source()).ReadAsArray()
        self.assertFalse((result == -9999.0).any())
        self.assertTrue(np.allclose(result[10:14, 10:14], self.array[10:14, 10:14], atol=3.0))
        self.assertTrue(np.array_equal(result[:5], self.array[:5]))

    def test_unique_names_for_repeated_runs(self):
        holed = self.array.copy()
        holed[5, 5] = -9999.0
        layer = self._layer(holed)
        first = dem.fill_nodata(layer, output_dir=self.tmp).source()
        second = dem.fill_nodata(layer, output_dir=self.tmp).source()
        self.assertNotEqual(first, second)

    def test_dem_without_nodata_value_is_unchanged(self):
        layer = self._layer(self.array, nodata=None)
        self.assertIs(dem.fill_nodata(layer, output_dir=self.tmp), layer)

    def test_bad_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "DEM"):
            dem.fill_nodata(None)
        with self.assertRaisesRegex(ValueError, "画素"):
            dem.fill_nodata(self._layer(self.array), distance=0)

    def test_holes_wider_than_distance_stay_empty(self):
        holed = self.array.copy()
        holed[5:25, 5:25] = -9999.0
        out = dem.fill_nodata(self._layer(holed), distance=2, output_dir=self.tmp)
        result = gdal.Open(out.source()).ReadAsArray()
        self.assertTrue((result == -9999.0).any())


class CheckDemTest(unittest.TestCase):
    def test_missing_and_broken_dems_get_a_next_action(self):
        with self.assertRaisesRegex(ValueError, "選択してください"):
            dem.check_dem(None)
        broken = QgsRasterLayer(os.path.join(tempfile.gettempdir(), "no_such_dem.tif"), "gone")
        with self.assertRaisesRegex(ValueError, "別の DEM"):
            dem.check_dem(broken)

    def test_a_readable_dem_passes(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "ok.tif")
        _write_dem(path, np.ones((5, 5), dtype=np.float32))
        dem.check_dem(QgsRasterLayer(path, "ok"))


if __name__ == "__main__":
    unittest.main()
