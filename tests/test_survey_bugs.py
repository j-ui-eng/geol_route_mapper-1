# -*- coding: utf-8 -*-
"""Regression tests for the problems found in the bug survey (T-076 to T-088)."""

import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from osgeo import gdal, osr
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.PyQt import sip

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core import attitude, basemap_generator, exporter, utils
from geol_route_mapper.core.trial_crs import reproject_trial
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget

CUSTOM = "+proj=tmerc +lat_0=36 +lon_0=137.9 +ellps=GRS80 +units=m"


def _folder(case):
    folder = tempfile.mkdtemp()
    case.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    return folder


def _raster(folder, gt, epsg, size=40, value=800.0):
    path = os.path.join(folder, f"{epsg}.tif")
    dataset = gdal.GetDriverByName("GTiff").Create(path, size, size, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform(gt)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    dataset.SetProjection(srs.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(np.full((size, size), value, np.float32))
    dataset = None
    return QgsRasterLayer(path, "dem")


def _point_layer(name, crs, x, y):
    layer = QgsVectorLayer("Point?field=a:integer", name, "memory")
    layer.setCrs(crs)
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    layer.dataProvider().addFeatures([feature])
    return layer


class TestExport(unittest.TestCase):
    def test_custom_crs_and_shared_names(self):
        crs = QgsCoordinateReferenceSystem.fromProj(CUSTOM)
        self.assertEqual(crs.authid(), "")
        # The text must recreate the same grid (names and proj options may differ).
        restored = QgsCoordinateReferenceSystem(utils.crs_text(crs))
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        a, b = (
            QgsCoordinateTransform(c, wgs84, QgsProject.instance()).transform(QgsPointXY(100, 100))
            for c in (restored, crs)
        )
        self.assertAlmostEqual(a.x(), b.x(), places=7)
        self.assertAlmostEqual(a.y(), b.y(), places=7)
        layers = [_point_layer("Streams", crs, 100, 100) for _ in range(2)]
        paths = exporter.export_layers_to_vector(layers, _folder(self))
        self.assertEqual(len(set(paths)), 2)
        point = next(QgsVectorLayer(paths[0], "r", "ogr").getFeatures()).geometry().asPoint()
        self.assertAlmostEqual(point.x(), 137.901, places=2)
        self.assertAlmostEqual(point.y(), 36.001, places=2)


class TestDemCrs(unittest.TestCase):
    def test_geographic_dem_gets_nodata_instead_of_zero(self):
        dem = _raster(_folder(self), (137.0, 0.0025, 0, 36.3, 0, -0.0025), 4326)
        out = utils.ensure_projected_dem(dem, output_dir=_folder(self))
        dataset = gdal.Open(out.source())
        band = dataset.GetRasterBand(1)
        data = band.ReadAsArray()
        self.assertEqual(band.GetNoDataValue(), -9999.0)
        self.assertFalse((data == 0).any())

    def test_web_mercator_is_reprojected_and_metre_grids_are_kept(self):
        mercator = _raster(_folder(self), (15250000, 10, 0, 4330000, 0, -10), 3857)
        self.assertTrue(utils.working_crs(mercator).authid().startswith("EPSG:326"))
        for epsg, gt in ((6676, (0, 10, 0, 400, 0, -10)), (32654, (300000, 10, 0, 4000000, 0, -10))):
            dem = _raster(_folder(self), gt, epsg)
            self.assertEqual(utils.working_crs(dem), dem.crs())


class TestSmallFixes(unittest.TestCase):
    def test_every_strike_survives_the_japanese_notation(self):
        for tenth in range(3600):
            for strike in (tenth / 10.0, (tenth / 10.0 + 0.04) % 360, (tenth / 10.0 - 0.04) % 360):
                back = attitude.parse_japanese_attitude(" ".join(attitude.format_japanese(strike, 30.0)))[0]
                self.assertLess(min(abs(back - strike), 360 - abs(back - strike)), 0.11)

    def test_overpass_remark_error_is_a_failure(self):
        answer = MagicMock()
        answer.__enter__.return_value.read.return_value = (
            b'{"elements": [], "remark": "runtime error: Query timed out"}'
        )
        with patch("urllib.request.urlopen", return_value=answer):
            with self.assertRaises(basemap_generator.OverpassError):
                basemap_generator._query_overpass("q", 1)

    def test_index_contours_with_a_fractional_interval(self):
        layer = QgsVectorLayer("LineString?field=ELEV:double", "c", "memory")
        features = []
        for value in (812.5, 815.0, 825.0, 840.0):
            feature = QgsFeature(layer.fields())
            feature.setAttributes([value])
            features.append(feature)
        layer.dataProvider().addFeatures(features)
        layer.selectByExpression(basemap_generator.index_expression("ELEV", 12.5))
        self.assertEqual(sorted(f["ELEV"] for f in layer.selectedFeatures()), [812.5, 825.0])


class TestRedrawInAnotherCrs(unittest.TestCase):
    def test_positions_and_grid_correction_follow_the_new_crs(self):
        source = QgsCoordinateReferenceSystem("EPSG:6676")
        target = QgsCoordinateReferenceSystem("EPSG:32654")
        trial = {
            "mode": "curved",
            "crs": "EPSG:6676",
            "azimuth_correction_deg": 0.0,
            "params": {
                "control_points": [[-40000.0, 28000.0, 900.0]],
                "outcrop_attitudes": [[-40000.0, 28000.0, 900.0, 30.0, 20.0]],
            },
        }
        moved = reproject_trial(trial, target)
        expected = QgsCoordinateTransform(source, target, QgsProject.instance()).transform(
            QgsPointXY(-40000.0, 28000.0)
        )
        point = moved["params"]["control_points"][0]
        self.assertAlmostEqual(point[0], expected.x(), places=3)
        self.assertEqual(point[:2], moved["params"]["outcrop_attitudes"][0][:2])
        self.assertNotAlmostEqual(moved["azimuth_correction_deg"], 0.0, places=1)
        self.assertEqual(trial["params"]["control_points"][0][0], -40000.0)
        self.assertIs(reproject_trial(trial, source), trial)


class TestPanelState(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self.dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, self.dock)

    def _change(self):
        dock = self.dock
        dock.rg_min_check.setChecked(True)
        dock.rg_min.setValue(900)
        dock.bm_contour_interval.setValue(2)
        dock.bm_stream_threshold.setValue(3)
        dock.rg_range.set_extent((QgsRectangle(0, 0, 100, 100), "EPSG:6676"))
        dock._set_line([[0, 0], [10, 10]], "EPSG:6676")

    def test_nothing_carries_into_a_new_project(self):
        self._change()
        self.dock._trial_rasters["Trial_01_x"] = {}
        self.dock._active_trial = "Trial_01_x"
        QgsProject.instance().clear()
        dock = self.dock
        self.assertFalse(dock.rg_min_check.isChecked())
        self.assertEqual(dock.bm_contour_interval.value(), 10.0)
        self.assertEqual(dock.bm_stream_threshold.value(), 25.0)
        self.assertIsNone(dock.rg_range.extent)
        self.assertIsNone(dock._line_xy)
        self.assertEqual(dock._trial_rasters, {})
        self.assertIsNone(dock._active_trial)

    def test_settings_come_back_with_the_project(self):
        self._change()
        path = os.path.join(_folder(self), "p.qgz")
        QgsProject.instance().write(path)
        QgsProject.instance().clear()
        QgsProject.instance().read(path)
        dock = self.dock
        self.assertTrue(dock.rg_min_check.isChecked())
        self.assertEqual(dock.rg_min.value(), 900)
        self.assertEqual(dock.bm_contour_interval.value(), 2)
        self.assertEqual(dock.bm_stream_threshold.value(), 3)
        self.assertEqual(dock.rg_range.extent[0].xMaximum(), 100)
        self.assertEqual(dock._line_xy, [[0, 0], [10, 10]])

    def test_reload_keeps_outcrops_without_attitude(self):
        dock = self.dock
        dock._model_crs = lambda: QgsCoordinateReferenceSystem("EPSG:6676")
        dock.st_coord_mode.setCurrentIndex(1)
        dock._apply_trial_data_to_ui({"mode": "curved", "crs": "EPSG:6676", "params": {
            "interpolation": "thin_plate",
            "control_points": [[0, 0, 1], [10, 0, 2], [0, 10, 3], [10, 10, 4]],
            "outcrop_attitudes": [[0, 0, 1, 30, 20]]}})
        points, attitudes = dock._read_curved_rows()
        self.assertEqual(len(points), 4)
        self.assertEqual(len(attitudes), 1)


if __name__ == "__main__":
    unittest.main()
