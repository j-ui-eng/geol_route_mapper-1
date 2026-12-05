# -*- coding: utf-8 -*-
"""GeoTrail structure points are selected by the exchange rules (T-066, T-067)."""

import os
import tempfile
import unittest
import zipfile

# Reuses the QGIS bootstrap of the main structure tests.
try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer

from geol_route_mapper.core.geotrail_import import (
    check_schema,
    import_geotrail_package,
    is_geotrail,
    read_geotrail_outcrops,
)

# Fixed export written by GeoTrail's ExchangeSampleTest.
SAMPLE = os.path.join(os.path.dirname(__file__), "data", "geotrail_structures_sample.geojson")


class TestGeoTrailImport(unittest.TestCase):
    def setUp(self):
        self.layer = QgsVectorLayer(SAMPLE, "structures", "ogr")
        self.assertTrue(self.layer.isValid())
        self.features = list(self.layer.getFeatures())
        self.names = [f.name() for f in self.layer.fields()]

    def _read(self):
        return read_geotrail_outcrops(
            self.layer,
            self.features,
            QgsCoordinateReferenceSystem("EPSG:6676"),
            lambda x, y: 100.0,
        )

    def test_selection_rules(self):
        by_id = {f.id(): f["outcrop_id"] for f in self.features}
        outcrops, skipped, overturned = self._read()
        excluded = {by_id[int(m.split()[1].rstrip(":"))] for m in skipped}
        self.assertEqual(
            excluded,
            {"vertical", "near_vertical_89_6", "joint", "fault", "foliation", "linear",
             "no_dip_direction"},
        )
        self.assertEqual(len(outcrops), len(self.features) - len(excluded))
        self.assertEqual(overturned, 1)

    def test_uses_true_north_right_hand_strike_and_dem_elevation(self):
        outcrops = self._read()[0]
        first = outcrops[0]  # jp_east_dip: N30E 40SE with 7.5 degrees west declination
        self.assertEqual(first[2:], (100.0, 22.5, 40.0))

    def test_schema_check(self):
        self.assertTrue(is_geotrail(self.names))
        self.assertFalse(is_geotrail(["strike", "dip"]))
        self.assertEqual(check_schema(self.names, ["1.0"]), (None, []))
        self.assertIn("未対応", check_schema(self.names, ["2.0"])[1][0])
        self.assertIn("版がない", check_schema(self.names, [None])[1][0])
        self.assertIsNotNone(check_schema(["rhr_strike", "dip"], ["1.0"])[0])

    def test_include_metadata_reads_unit_id_and_role(self):
        outcrops, _, _ = read_geotrail_outcrops(
            self.layer,
            self.features,
            QgsCoordinateReferenceSystem("EPSG:6676"),
            lambda x, y: 100.0,
            include_metadata=True,
        )
        self.assertEqual(len(outcrops[0]), 6)
        self.assertEqual(outcrops[0][5]["unit_label"], "U1")
        self.assertEqual(outcrops[0][5]["role"], "boundary")

    def test_import_geotrail_zip_creates_single_group_with_all_layers(self):
        empty_fc = '{"type":"FeatureCollection","features":[]}'
        with open(SAMPLE, "r", encoding="utf-8") as f:
            structures_fc = f.read()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            zip_path = os.path.join(tmp, "sample_export.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("sample_01_routes.geojson", empty_fc)
                zf.writestr("sample_02_outcrops.geojson", empty_fc)
                zf.writestr("sample_03_structures.geojson", structures_fc)
                zf.writestr("sample_04_samples.geojson", empty_fc)

            proj = QgsProject()
            try:
                extract_dir = os.path.join(tmp, "extracted")
                res = import_geotrail_package(zip_path, project=proj, extract_dir=extract_dir)
                self.assertEqual(res["group_name"], "GeoTrail_Exchange sample")
                self.assertEqual(len(res["layers"]), 4)
                self.assertIsNotNone(res["structures_layer"])
                group = proj.layerTreeRoot().findGroup("GeoTrail_Exchange sample")
                self.assertIsNotNone(group)
                names = [child.layer().name() for child in group.children()]
                self.assertEqual(
                    names,
                    [
                        "sample_03_structures",
                        "sample_04_samples",
                        "sample_02_outcrops",
                        "sample_01_routes",
                    ],
                )
            finally:
                proj.removeAllMapLayers()
                proj.clear()


if __name__ == "__main__":
    unittest.main()
