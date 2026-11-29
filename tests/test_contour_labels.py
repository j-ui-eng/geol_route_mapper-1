# -*- coding: utf-8 -*-
"""Unit tests for contour elevation labels (T-029)."""

import os
import sys
import unittest

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARENT_DIR = os.path.dirname(_PLUGIN_DIR)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PROCESSING_PATH = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PROCESSING_PATH) and _PROCESSING_PATH not in sys.path:
    sys.path.append(_PROCESSING_PATH)

from qgis.core import QgsApplication, QgsProject, QgsVectorLayer  # noqa: E402

from geol_route_mapper.core.basemap_generator import (  # noqa: E402
    LABEL_ALL,
    LABEL_INDEX,
    LABEL_NONE,
    create_basemap_groups,
    style_contour_layer,
)


def _contour_layer(name="contours"):
    layer = QgsVectorLayer("LineString?crs=EPSG:32654&field=ELEV:double", name, "memory")
    assert layer.isValid()
    return layer


class ContourLabelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One QgsApplication per process: re-initialising after exitQgis() crashes.
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()

    def _rule(self, layer):
        labeling = layer.labeling()
        self.assertEqual(labeling.type(), "rule-based")
        return labeling.rootRule().children()[0]

    def test_index_mode_labels_only_index_contours(self):
        layer = _contour_layer()
        style_contour_layer(layer, index_interval=50.0, label_mode=LABEL_INDEX)
        self.assertTrue(layer.labelsEnabled())
        rule = self._rule(layer)
        self.assertIn("% 50 = 0", rule.filterExpression())
        self.assertEqual(rule.settings().fieldName, 'to_int("ELEV")')
        self.assertTrue(rule.settings().isExpression)
        self.assertGreater(rule.settings().repeatDistance, 0)

    def test_all_mode_has_no_filter(self):
        layer = _contour_layer()
        style_contour_layer(layer, label_mode=LABEL_ALL)
        self.assertTrue(layer.labelsEnabled())
        self.assertEqual(self._rule(layer).filterExpression(), "")

    def test_none_mode_disables_labels(self):
        layer = _contour_layer()
        style_contour_layer(layer, label_mode=LABEL_INDEX)
        style_contour_layer(layer, label_mode=LABEL_NONE)
        self.assertFalse(layer.labelsEnabled())
        self.assertIsNone(layer.labeling())

    def test_groups_use_english_names_and_replace_legacy_groups(self):
        project = QgsProject()
        root = project.layerTreeRoot()
        for legacy in ("ベースマップ_等高線のみ", "ベースマップ_沢・道入り"):
            root.addGroup(legacy)
        create_basemap_groups(_contour_layer(), project=project)
        names = [child.name() for child in root.children()]
        self.assertEqual(names, ["Basemap_Contours_Only", "Basemap_Streams_Roads"])

    def test_both_groups_have_same_labeling(self):
        project = QgsProject()
        layer = _contour_layer()
        style_contour_layer(layer, index_interval=50.0, label_mode=LABEL_INDEX)
        create_basemap_groups(layer, index_interval=50.0, project=project, label_mode=LABEL_INDEX)
        root = project.layerTreeRoot()
        for group_name in ("Basemap_Contours_Only", "Basemap_Streams_Roads"):
            group = root.findGroup(group_name)
            self.assertIsNotNone(group)
            layers = [n.layer() for n in group.findLayers() if n.layer().name() == "contours"]
            self.assertEqual(len(layers), 1)
            self.assertTrue(layers[0].labelsEnabled())
            self.assertIn("% 50 = 0", self._rule(layers[0]).filterExpression())


if __name__ == "__main__":
    unittest.main()
