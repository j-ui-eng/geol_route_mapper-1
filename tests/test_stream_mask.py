# -*- coding: utf-8 -*-
"""Unit tests for slope-based masking of stream cells on flat terrain (T-026)."""

import os
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, osr

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARENT_DIR = os.path.dirname(_PLUGIN_DIR)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PROCESSING_PATH = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PROCESSING_PATH) and _PROCESSING_PATH not in sys.path:
    sys.path.append(_PROCESSING_PATH)

from geol_route_mapper.core.basemap_generator import (  # noqa: E402
    area_ha_to_cells,
    mask_flat_stream_cells,
)

CELL = 10.0
ROWS = COLS = 100


def _write_raster(path, array, dtype, nodata=None):
    ds = gdal.GetDriverByName("GTiff").Create(path, COLS, ROWS, 1, dtype)
    ds.SetGeoTransform((0.0, CELL, 0.0, ROWS * CELL, 0.0, -CELL))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    if nodata is not None:
        band.SetNoDataValue(nodata)
    band.WriteArray(array)
    band.FlushCache()
    ds = None


class StreamMaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Another test class may have called QgsApplication.exitQgis(), which
        # deregisters GDAL drivers for the rest of the process.
        gdal.AllRegister()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="geol_stream_mask_")
        # Left half (cols 0-49): plain, ~0.1 deg. Right half: steep slope, ~20 deg.
        dem = np.zeros((ROWS, COLS), dtype="float32")
        dem[:, :50] = 100.0 + 0.0175 * np.arange(ROWS)[:, None] * CELL * 0.1
        dem[:, 50:] = 100.0 + 0.36 * np.arange(ROWS)[:, None] * CELL
        self.dem_path = os.path.join(self.tmp, "dem.tif")
        _write_raster(self.dem_path, dem, gdal.GDT_Float32)

        stream = np.zeros((ROWS, COLS), dtype="int32")
        stream[10:90, 25] = 1  # channel on the plain
        stream[10:90, 75] = 2  # channel on the steep slope
        self.stream_path = os.path.join(self.tmp, "stream.tif")
        _write_raster(self.stream_path, stream, gdal.GDT_Int32, nodata=0)
        self.out_path = os.path.join(self.tmp, "masked.tif")

    def _read_out(self):
        ds = gdal.Open(self.out_path)
        arr = ds.GetRasterBand(1).ReadAsArray()
        nodata = ds.GetRasterBand(1).GetNoDataValue()
        ds = None
        return arr, nodata

    def test_plain_stream_removed_and_steep_stream_kept(self):
        kept = mask_flat_stream_cells(self.stream_path, self.dem_path, self.out_path, 2.0)
        arr, nodata = self._read_out()
        self.assertEqual(nodata, 0)
        self.assertEqual(int((arr == 1).sum()), 0)
        self.assertGreater(int((arr == 2).sum()), 70)
        self.assertEqual(kept, int((arr > 0).sum()))

    def test_zero_threshold_keeps_everything(self):
        mask_flat_stream_cells(self.stream_path, self.dem_path, self.out_path, 0.0)
        arr, _ = self._read_out()
        self.assertEqual(int((arr == 1).sum()), 80)
        self.assertEqual(int((arr == 2).sum()), 80)

    def test_high_threshold_removes_all(self):
        kept = mask_flat_stream_cells(self.stream_path, self.dem_path, self.out_path, 60.0)
        self.assertEqual(kept, 0)

    def test_area_ha_to_cells_scales_with_resolution(self):
        class _FakeDem:
            def __init__(self, px, py):
                self._px, self._py = px, py

            def rasterUnitsPerPixelX(self):
                return self._px

            def rasterUnitsPerPixelY(self):
                return self._py

        self.assertEqual(area_ha_to_cells(_FakeDem(5.0, -5.0), 25.0), 10000)
        self.assertEqual(area_ha_to_cells(_FakeDem(10.0, -10.0), 25.0), 2500)
        self.assertEqual(area_ha_to_cells(_FakeDem(30.0, -30.0), 0.1), 50)


if __name__ == "__main__":
    unittest.main()
