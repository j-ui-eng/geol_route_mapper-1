# -*- coding: utf-8 -*-
"""Joining several DEMs into one before the basemap."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_patch import patch_ui  # noqa: E402
import test_coordinates_and_trials as coords  # noqa: E402  (starts QGIS)

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsRectangle  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from geol_route_mapper.core.dem import mosaic_dems  # noqa: E402


def _write(path, x0, y_top, cell, size, value, epsg=6676):
    """A ``size`` x ``size`` DEM whose height rises eastward from ``value``."""
    ds = gdal.GetDriverByName("GTiff").Create(path, size, size, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x0, cell, 0, y_top, 0, -cell))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    cols = np.arange(size, dtype=np.float32) * cell
    ds.GetRasterBand(1).WriteArray(np.tile(value + cols / 10.0, (size, 1)))
    ds = None
    return path


def _value(path, x, y):
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    col, row = int((x - gt[0]) / gt[1]), int((y - gt[3]) / gt[5])
    band = ds.GetRasterBand(1)
    value = float(band.ReadAsArray(col, row, 1, 1)[0, 0])
    return value, band.GetNoDataValue()


def _bounds(path):
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    xmax = gt[0] + gt[1] * ds.RasterXSize
    ymin = gt[3] + gt[5] * ds.RasterYSize
    return gt[0], ymin, xmax, gt[3], gt[1]


class TestMosaic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _path(self, name, *args, **kwargs):
        return _write(os.path.join(self.tmp, f"{name}.tif"), *args, **kwargs)

    def test_tiles_join_on_the_main_grid_and_main_wins_overlap(self):
        # west: x -44000..-43000 at 10 m; east: x -43100..-42100 at 20 m
        # (100 m overlap), heights 900 and 2000 so the source is visible.
        west = self._path("west", -44000, 28500, 10, 100, 900)
        east = self._path("east", -43100, 28500, 20, 50, 2000)
        out = os.path.join(self.tmp, "mosaic.tif")
        self.assertEqual(mosaic_dems(west, [east], out), out)
        xmin, _, xmax, _, cell = _bounds(out)
        self.assertAlmostEqual(cell, 10.0)
        self.assertAlmostEqual(xmin, -44000)
        self.assertAlmostEqual(xmax, -42100)
        self.assertLess(_value(out, -43995, 28000)[0], 1000)  # west only
        self.assertGreater(_value(out, -42200, 28000)[0], 1999)  # east only
        self.assertLess(_value(out, -43050, 28000)[0], 1000)  # overlap: main DEM

    def test_other_crs_is_reprojected_and_gaps_are_nodata(self):
        west = self._path("west", -44000, 28500, 10, 100, 900)
        east_6676 = self._path("e6676", -42500, 28500, 10, 100, 2000)
        east = os.path.join(self.tmp, "e4326.tif")
        gdal.Warp(east, east_6676, dstSRS="EPSG:4326")
        out = os.path.join(self.tmp, "mosaic.tif")
        mosaic_dems(west, [east], out)
        srs = osr.SpatialReference(wkt=gdal.Open(out).GetProjection())
        self.assertEqual(srs.GetAuthorityCode(None), "6676")
        self.assertGreater(_value(out, -42000, 28000)[0], 1999)
        value, nodata = _value(out, -42750, 28000)  # between the tiles
        self.assertIsNotNone(nodata)
        self.assertEqual(value, nodata)

    def test_only_the_range_is_joined(self):
        west = self._path("west", -44000, 28500, 10, 100, 900)
        east = self._path("east", -43100, 28500, 20, 50, 2000)
        out = os.path.join(self.tmp, "mosaic.tif")
        mosaic_dems(west, [east], out, bounds=(-43205, 28000, -42903, 28100))
        xmin, ymin, xmax, ymax, _ = _bounds(out)
        # Snapped outward to the 10 m grid, plus two cells of margin.
        self.assertAlmostEqual(xmin, -43230)
        self.assertAlmostEqual(xmax, -42880)
        self.assertAlmostEqual(ymin, 27980)
        self.assertAlmostEqual(ymax, 28120)
        self.assertGreater(_value(out, -42950, 28050)[0], 1999)

    def test_range_outside_every_dem_is_refused(self):
        west = self._path("west", -44000, 28500, 10, 100, 900)
        east = self._path("east", -43100, 28500, 20, 50, 2000)
        with self.assertRaises(ValueError):
            mosaic_dems(west, [east], os.path.join(self.tmp, "m.tif"), bounds=(0, 0, 10, 10))

    def test_no_other_dem_returns_the_main_dem(self):
        west = self._path("west", -44000, 28500, 10, 100, 900)
        out = os.path.join(self.tmp, "m.tif")
        self.assertEqual(mosaic_dems(west, [], out), west)
        self.assertEqual(mosaic_dems(west, [west], out), west)
        self.assertFalse(os.path.exists(out))


class TestDockMosaic(unittest.TestCase):
    setUp_coords = coords.TestDockLatLon.setUp  # dem6676: X -44000..-43000

    def setUp(self):
        self.setUp_coords()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.east = QgsRasterLayer(
            _write(os.path.join(self.tmp, "east.tif"), -43000, 28500, 10, 100, 1000), "east"
        )
        QgsProject.instance().addMapLayer(self.east)

    def _dock(self):
        from qgis.gui import QgsMapCanvas

        from geol_route_mapper.ui import main_dock

        canvas = QgsMapCanvas()
        canvas.setDestinationCrs(self.dem.crs())
        iface = MagicMock()
        iface.mapCanvas.return_value = canvas
        dock = main_dock.GeolRouteMapperDockWidget(iface)
        dock.bm_dem_combo.setLayer(self.dem)
        dock.bm_fetch_roads.setChecked(False)
        return dock

    def _check(self, dock, name):
        combo = dock.bm_extra_dems
        names = [combo.itemText(i) for i in range(combo.count())]
        combo.setItemCheckState(names.index(name), Qt.Checked)
        return names

    def _generate(self, dock):
        from geol_route_mapper.core import basemap_generator

        messages = []
        with patch_ui("notify_user", lambda *a, **k: messages.append(a[2])), patch.object(
            basemap_generator, "fetch_osm_roads", lambda *a, **k: None
        ), patch_ui("default_trials_dir", lambda: os.path.join(self.tmp, "trials")):
            dock._on_generate_basemap()
        return messages

    def _mosaic(self):
        return next(
            layer
            for layer in QgsProject.instance().mapLayers().values()
            if layer.name() == "DEM_mosaic"
        )

    def test_list_offers_other_dems_and_follows_the_project(self):
        dock = self._dock()
        names = self._check(dock, "east")
        self.assertNotIn("dem6676", names)  # the chosen DEM is not offered twice
        extra = QgsRasterLayer(
            _write(os.path.join(self.tmp, "north.tif"), -44000, 29500, 10, 100, 1200), "north"
        )
        QgsProject.instance().addMapLayer(extra)
        combo = dock.bm_extra_dems
        self.assertIn("north", [combo.itemText(i) for i in range(combo.count())])
        self.assertEqual(combo.checkedItems(), ["east"])  # the check is kept
        QgsProject.instance().removeMapLayer(self.east.id())
        self.assertEqual(dock._extra_dems(), [])

    def test_basemap_covers_every_checked_dem(self):
        dock = self._dock()
        self._check(dock, "east")
        messages = self._generate(dock)
        self.assertIn("生成しました", messages[-1])
        contours = next(
            layer
            for layer in QgsProject.instance().mapLayers().values()
            if layer.name().startswith("Contours")
        )
        # The chosen DEM alone ends at x = -43000; contours reach both DEMs.
        self.assertLess(contours.extent().xMinimum(), -43800)
        self.assertGreater(contours.extent().xMaximum(), -42500)
        node = QgsProject.instance().layerTreeRoot().findLayer(self._mosaic().id())
        self.assertFalse(node.isVisible())  # kept, but not drawn
        self.assertEqual(dock.bm_dem_combo.currentLayer(), self.dem)

    def test_with_a_range_only_the_range_is_joined(self):
        dock = self._dock()
        self._check(dock, "east")
        dock.bm_range.set_extent((QgsRectangle(-43200, 28000, -42800, 28200), "EPSG:6676"))
        self.assertIn("生成しました", self._generate(dock)[-1])
        extent = self._mosaic().extent()
        self.assertGreaterEqual(extent.xMinimum(), -43230)
        self.assertLessEqual(extent.xMaximum(), -42770)
        self.assertGreaterEqual(extent.yMinimum(), 27970)

    def test_without_other_dems_nothing_is_joined(self):
        dock = self._dock()
        self.assertIn("生成しました", self._generate(dock)[-1])
        names = [layer.name() for layer in QgsProject.instance().mapLayers().values()]
        self.assertNotIn("DEM_mosaic", names)


if __name__ == "__main__":
    unittest.main()
