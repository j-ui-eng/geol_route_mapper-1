# -*- coding: utf-8 -*-
"""Extrapolated boundary parts and outcrops projected onto a section."""

import unittest

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsVectorLayer

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core.extrapolation import mark_extrapolation
from geol_route_mapper.core.section_projection import apparent_dip, project_outcrops


class TestExtrapolation(unittest.TestCase):
    def test_line_is_split_at_the_distance(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:6676", "Geologic_Boundary_t", "memory")
        feature = QgsFeature()
        feature.setGeometry(
            QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(1000, 0)])
        )
        layer.dataProvider().addFeatures([feature])
        result = mark_extrapolation(layer, [(0.0, 0.0)], 300.0)
        lengths = {f["near"]: f.geometry().length() for f in result.getFeatures()}
        self.assertAlmostEqual(lengths[1], 300.0, delta=2.0)
        self.assertAlmostEqual(lengths[0], 700.0, delta=2.0)
        self.assertEqual(len(result.renderer().rootRule().children()), 2)


class TestSectionProjection(unittest.TestCase):
    def test_apparent_dip_follows_the_section_direction(self):
        # RHR strike 0: the bed dips to the east.
        self.assertAlmostEqual(apparent_dip(0.0, 30.0, 90.0), 30.0)
        self.assertAlmostEqual(apparent_dip(0.0, 30.0, 270.0), -30.0)
        self.assertAlmostEqual(apparent_dip(0.0, 30.0, 0.0), 0.0)
        self.assertAlmostEqual(apparent_dip(0.0, 45.0, 30.0), 26.565, places=2)

    def test_only_outcrops_beside_the_segment_are_kept(self):
        outcrops = [
            (500.0, 40.0, 100.0, 0.0, 30.0),
            (500.0, 400.0, 100.0, 0.0, 30.0),
            (-50.0, 0.0, 100.0, None, None),
        ]
        result = project_outcrops(outcrops, (0.0, 0.0), (1000.0, 0.0), 100.0)
        self.assertEqual([item["number"] for item in result], [1])
        self.assertAlmostEqual(result[0]["distance"], 500.0)
        self.assertAlmostEqual(result[0]["offset"], 40.0)
        self.assertAlmostEqual(result[0]["apparent"], 30.0)


if __name__ == "__main__":
    unittest.main()
