# -*- coding: utf-8 -*-
"""Outcrop layers, saved profile rasters and per-layer export names."""

import json
import os
import shutil
import tempfile
import unittest

import numpy as np
from osgeo import gdal
from qgis.core import QgsProject, QgsVectorLayer

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core.exporter import export_layers_to_vector
from geol_route_mapper.core.outcrop_points import create_outcrop_layer, trial_outcrops
from geol_route_mapper.core.persistence import persist_raster, resolve_path


def _flat_raster(path, value):
    dataset = gdal.GetDriverByName("GTiff").Create(path, 10, 10, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((0.0, 1.0, 0.0, 10.0, 0.0, -1.0))
    dataset.GetRasterBand(1).WriteArray(np.full((10, 10), value))
    dataset = None
    return path


class TestTrialRecords(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.raster = _flat_raster(os.path.join(self.folder, "surface.tif"), 100.0)

    def test_outcrop_layer_records_misfit(self):
        trial = {
            "mode": "curved",
            "params": {
                "control_points": [[5.0, 5.0, 103.0], [50.0, 50.0, 90.0]],
                "outcrop_attitudes": [[5.0, 5.0, 103.0, 210.0, 50.0]],
            },
        }
        layer, worst = create_outcrop_layer(
            trial_outcrops(trial), self.raster, "EPSG:6676", "Outcrops_t"
        )
        features = list(layer.getFeatures())
        self.assertEqual(len(features), 2)
        self.assertAlmostEqual(features[0]["misfit_m"], 3.0)
        self.assertEqual(features[0]["label"], "1: 210/50")
        self.assertFalse(features[1]["misfit_m"])  # outside the surface
        self.assertAlmostEqual(worst, 3.0)

    def test_strike_line_trial_has_no_reference_outcrop(self):
        trial = {"mode": "planar", "params": {"line_xy": [[0, 0], [1, 1]]}}
        self.assertEqual(trial_outcrops(trial), [])

    def test_saved_raster_is_found_after_the_folder_moves(self):
        saved = persist_raster(self.raster, os.path.join(self.folder, "a"), "s")
        second = persist_raster(self.raster, os.path.join(self.folder, "a"), "s")
        self.assertNotEqual(saved, second)
        moved = os.path.join(self.folder, "b")
        os.rename(os.path.join(self.folder, "a"), moved)
        self.assertEqual(resolve_path(saved, moved), os.path.join(moved, "s.tif"))
        self.assertIsNone(resolve_path(os.path.join(self.folder, "x.tif"), moved))

    def test_export_names_each_layer(self):
        layers = [
            QgsVectorLayer("Point?crs=EPSG:4326&field=a:integer", name, "memory")
            for name in ("first", "second")
        ]
        for layer in layers:
            provider = layer.dataProvider()
            from qgis.core import QgsFeature, QgsGeometry

            feature = QgsFeature(layer.fields())
            feature.setGeometry(QgsGeometry.fromWkt("Point (138 36)"))
            provider.addFeatures([feature])
        paths = export_layers_to_vector(
            layers,
            os.path.join(self.folder, "out"),
            stratum_names={layers[0].id(): "Monoclinic"},
        )
        names = []
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                names.append(json.load(handle)["features"][0]["properties"]["stratum_name"])
        self.assertEqual(names, ["Monoclinic", "second"])


if __name__ == "__main__":
    unittest.main()
