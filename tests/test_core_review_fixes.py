# -*- coding: utf-8 -*-
"""Regression tests for the small fixes in the outcrop, GeoTrail and trial core modules."""

import json
import os
import tempfile
import unittest
import zipfile

import sys

sys.path.insert(0, os.path.dirname(__file__))
import test_persistence_and_picking  # noqa: E402,F401  (starts QGIS with all data providers)

from qgis.core import QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer

from geol_route_mapper.core.geotrail_import import import_geotrail_package
from geol_route_mapper.core.outcrop_entry import MODE_DIPDIR, check_elevation, compose_attitude
from geol_route_mapper.core.outcrop_import import PointFile, read_outcrops, sniff_point_file
from geol_route_mapper.core.attitude import CONVENTION_RHR
from geol_route_mapper.core.trials import load_trial_json, normalize_trial_data, save_trial_json, next_trial_index

SAMPLE = os.path.join(os.path.dirname(__file__), "data", "geotrail_structures_sample.geojson")


class OutcropImportFixesTest(unittest.TestCase):
    def _layer(self, elevation):
        layer = QgsVectorLayer("Point?crs=EPSG:6676&field=elevation:string&field=strike:string&field=dip:string", "p", "memory")
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(-43500, 28000)))
        feature.setAttributes([elevation, "30", "20"])
        layer.dataProvider().addFeature(feature)
        return layer

    def test_blank_elevation_cell_asks_the_dem(self):
        for text in ("", "   ", " \t"):
            layer = self._layer(text)
            rows, skipped = read_outcrops(
                layer, list(layer.getFeatures()), layer.crs(),
                {"elevation": "elevation", "strike": "strike", "dip": "dip"}, CONVENTION_RHR,
                elevation_of=lambda x, y: 812.345,
            )
            self.assertEqual((skipped, rows[0][2]), ([], round(812.345, 2)), repr(text))

    def test_quoted_header_and_geographic_columns_and_missing_crs(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = os.path.join(folder, "p.csv")
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write('"name, site",lon,lat,strike,dip\nA1,138.0,36.0,30,20\n')
            self.assertEqual(sniff_point_file(path), ("lon", "lat", True))
            with PointFile(path, "EPSG:4326") as source:
                self.assertTrue(source.layer.isValid())
                self.assertEqual(source.layer.featureCount(), 1)
                self.assertIn("name, site", [f.name() for f in source.layer.fields()])
            with self.assertRaises(ValueError) as ctx:
                PointFile(path, None)
            self.assertIn("座標系", str(ctx.exception))
            self.assertIsNone(sniff_point_file(os.path.join(folder, "x.gpkg")))


class OutcropEntryFixesTest(unittest.TestCase):
    def test_dip_azimuth_out_of_range_is_refused(self):
        for bad in ("-10", "400"):
            with self.assertRaises(ValueError) as ctx:
                compose_attitude(MODE_DIPDIR, {"azimuth": bad, "dip": "30"})
            self.assertIn("0〜360", str(ctx.exception))
        self.assertEqual(compose_attitude(MODE_DIPDIR, {"azimuth": "360", "dip": "30"}), "270 30")

    def test_non_numeric_elevation_is_japanese_error(self):
        with self.assertRaises(ValueError) as ctx:
            check_elevation("abc")
        self.assertIn("数値", str(ctx.exception))
        self.assertEqual(check_elevation("812.5"), 812.5)


class TrialFixesTest(unittest.TestCase):
    def test_none_declination_and_empty_params_with_a_removed_model(self):
        data = normalize_trial_data({"mode": "planar", "declination_west_deg": None, "params": {}})
        self.assertEqual(data["declination_west_deg"], 0.0)
        with self.assertRaises(ValueError):
            normalize_trial_data({"mode": "thin_plate", "params": {}})

    def test_broken_json_gives_a_japanese_error_with_the_path(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = os.path.join(folder, "trial_01.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"mode": "planar", ')
            with self.assertRaises(ValueError) as ctx:
                load_trial_json(path)
            self.assertIn(path, str(ctx.exception))

    def test_trial_numbers_ignore_case_like_the_index_function(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name in ("Trial_03.JSON", "trial_02.json"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    json.dump({}, handle)
            self.assertEqual(next_trial_index(folder), 4)
            data = {"mode": "planar", "model_name": "m", "contour_interval": 10.0,
                    "params": {"x0": 0, "y0": 0, "z0": 0, "strike_deg": 0, "dip_deg": 10}}
            path = save_trial_json(data, folder)
            self.assertTrue(os.path.basename(path).lower().startswith("trial_04"))


class GeoTrailReimportTest(unittest.TestCase):
    def test_importing_the_same_package_again_into_the_same_folder(self):
        empty = '{"type":"FeatureCollection","features":[]}'
        with open(SAMPLE, encoding="utf-8") as handle:
            structures = handle.read()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            zip_path = os.path.join(tmp, "again.zip")
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("a_01_routes.geojson", empty)
                archive.writestr("a_03_structures.geojson", structures)
            project, folder = QgsProject(), os.path.join(tmp, "unpacked")
            try:
                first = import_geotrail_package(zip_path, project=project, extract_dir=folder)
                second = import_geotrail_package(zip_path, project=project, extract_dir=folder)
                groups = [c.name() for c in project.layerTreeRoot().children()]
                self.assertEqual(groups, [second["group_name"]])  # replaced, not doubled
                self.assertEqual(len(project.mapLayers()), len(second["layers"]))
                self.assertEqual(first["group_name"], second["group_name"])
            finally:
                project.removeAllMapLayers()
                project.clear()


if __name__ == "__main__":
    unittest.main()
