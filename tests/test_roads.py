# -*- coding: utf-8 -*-
"""Unit tests for OSM road fetching and the local-file fallback (T-024, T-025)."""

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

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

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsRasterLayer,
)
from processing.core.Processing import Processing  # noqa: E402

from geol_route_mapper.core import roads as bg  # noqa: E402


def _urlopen_returning(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    ctx = MagicMock()
    ctx.__enter__.return_value = resp
    ctx.__exit__.return_value = False
    return MagicMock(return_value=ctx)


class OverpassTimeoutTest(unittest.TestCase):
    def test_small_area_adds_little(self):
        self.assertEqual(bg.compute_overpass_timeout(0, base=15), 15)
        self.assertEqual(bg.compute_overpass_timeout(20, base=15), 20)

    def test_large_area_is_capped(self):
        self.assertEqual(bg.compute_overpass_timeout(10000, base=15), 60)


class FetchRoadsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One QgsApplication per process: re-initialising after exitQgis() crashes.
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()
        Processing.initialize()
        gdal.AllRegister()

        cls.tmp = tempfile.mkdtemp(prefix="geol_roads_test_")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.dem_path = os.path.join(cls.tmp, "dem.tif")
        ds = gdal.GetDriverByName("GTiff").Create(cls.dem_path, 100, 100, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((500000.0, 10.0, 0.0, 3900000.0, 0.0, -10.0))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(32654)
        ds.SetProjection(srs.ExportToWkt())
        ds.GetRasterBand(1).WriteArray(np.full((100, 100), 100.0, dtype="float32"))
        ds = None

    def setUp(self):
        self.dem = QgsRasterLayer(self.dem_path, "dem")
        self.assertTrue(self.dem.isValid())
        to_wgs = QgsCoordinateTransform(
            self.dem.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()
        )
        self.center = to_wgs.transform(self.dem.extent().center())

    def _write_local_roads(self):
        cx, cy = self.center.x(), self.center.y()
        features = [
            {  # inside the DEM
                "type": "Feature",
                "properties": {"name": "inside"},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[cx - 0.001, cy], [cx + 0.001, cy]],
                },
            },
            {  # about 100 km away
                "type": "Feature",
                "properties": {"name": "outside"},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[cx + 1.0, cy + 1.0], [cx + 1.01, cy + 1.0]],
                },
            },
        ]
        path = os.path.join(tempfile.mkdtemp(dir=self.tmp), "roads.geojson")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"type": "FeatureCollection", "features": features}, f)
        return path

    def test_failure_tries_every_endpoint_then_calls_picker(self):
        picker = MagicMock(return_value="")
        with patch.object(
            bg.urllib.request, "urlopen", side_effect=urllib.error.URLError("offline")
        ) as urlopen:
            result = bg.fetch_osm_roads(self.dem, fallback_file_picker=picker)
        self.assertIsNone(result)
        self.assertEqual(urlopen.call_count, len(bg.OVERPASS_ENDPOINTS))
        picker.assert_called_once()

    def test_cancelled_picker_returns_none_without_error(self):
        with patch.object(bg.urllib.request, "urlopen", side_effect=TimeoutError("slow")):
            result = bg.fetch_osm_roads(self.dem, fallback_file_picker=lambda: "")
        self.assertIsNone(result)

    def test_mirror_is_used_when_primary_fails(self):
        payload = {
            "elements": [
                {"type": "node", "id": 1, "lat": self.center.y(), "lon": self.center.x()},
                {"type": "node", "id": 2, "lat": self.center.y(), "lon": self.center.x() + 0.001},
                {"type": "way", "id": 10, "nodes": [1, 2], "tags": {"highway": "track"}},
            ]
        }
        good = _urlopen_returning(payload)
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.URLError("primary down")
            return good(req, timeout=timeout)

        picker = MagicMock(return_value="")
        with patch.object(bg.urllib.request, "urlopen", side_effect=fake_urlopen):
            layer = bg.fetch_osm_roads(self.dem, fallback_file_picker=picker)
        self.assertEqual(calls, list(bg.OVERPASS_ENDPOINTS))
        picker.assert_not_called()
        self.assertIsNotNone(layer)
        self.assertTrue(layer.isValid())
        self.assertEqual(layer.featureCount(), 1)

    def test_local_roads_are_clipped_to_dem_extent(self):
        path = self._write_local_roads()
        with patch.object(bg.urllib.request, "urlopen", side_effect=OSError("offline")):
            layer = bg.fetch_osm_roads(self.dem, fallback_file_picker=lambda: path)
        self.assertIsNotNone(layer)
        self.assertTrue(layer.isValid())
        self.assertEqual(layer.featureCount(), 1)
        self.assertEqual(next(layer.getFeatures())["name"], "inside")
        self.assertEqual(layer.crs(), self.dem.crs())

    def test_invalid_local_file_returns_none(self):
        missing = os.path.join(self.tmp, "does_not_exist.geojson")
        with patch.object(bg.urllib.request, "urlopen", side_effect=OSError("offline")):
            layer = bg.fetch_osm_roads(self.dem, fallback_file_picker=lambda: missing)
        self.assertIsNone(layer)


if __name__ == "__main__":
    unittest.main()
