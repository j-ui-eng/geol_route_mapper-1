# -*- coding: utf-8 -*-
"""QgsField creation must not emit the QVariant deprecation warning (T-021)."""

import os
import sys
import unittest
import warnings
from unittest.mock import MagicMock, patch

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARENT_DIR = os.path.dirname(_PLUGIN_DIR)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PROCESSING_PATH = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PROCESSING_PATH) and _PROCESSING_PATH not in sys.path:
    sys.path.append(_PROCESSING_PATH)

from qgis.PyQt.QtCore import QVariant  # noqa: E402
from qgis.core import QgsApplication, QgsVectorLayer  # noqa: E402

from geol_route_mapper.core import exporter, outcrop_points, utils  # noqa: E402


class ExporterFieldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One QgsApplication per process: re-initialising after exitQgis() crashes.
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()

    def test_make_field_types_and_length(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            text = exporter._make_field("stroke_color", "string", 16)
            number = exporter._make_field("stroke_width", "double")
        self.assertEqual(text.name(), "stroke_color")
        self.assertEqual(text.length(), 16)
        self.assertEqual(text.type(), QVariant.String)
        self.assertEqual(number.type(), QVariant.Double)

    def test_make_field_uses_qmetatype_on_new_qgis(self):
        from qgis.core import Qgis

        field = utils.make_field("symbol_strike", "double")
        self.assertEqual(field.type(), QVariant.Double)
        self.assertEqual(utils._USE_QMETATYPE, Qgis.versionInt() >= 33800)
        self.assertIs(exporter._make_field, utils.make_field)

    def test_input_layer_style_emits_no_deprecation(self):
        layer = QgsVectorLayer(
            "Point?crs=EPSG:32654&field=strike:double&field=dip:double&field=kind:string&field=label:string",
            "readings",
            "memory",
        )
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            outcrop_points.style_input_layer(layer)
        self.assertGreaterEqual(layer.fields().indexFromName("symbol_strike"), 0)
        self.assertEqual(layer.fields().field("symbol_strike").type(), QVariant.Double)

    def test_clone_with_style_attributes_emits_no_deprecation(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:32654&field=id:integer", "l", "memory")
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            clone = exporter._clone_with_style_attributes(layer, stratum_name="s")
        names = [f.name() for f in clone.fields()]
        self.assertIn("stroke_color", names)
        self.assertIn("stroke_width", names)
        self.assertIn("stratum_name", names)
        self.assertNotIn("fill_color", names)

    def test_polygon_layer_includes_fill_color_for_geotrail(self):
        layer = QgsVectorLayer("Polygon?crs=EPSG:32654&field=id:integer", "poly", "memory")
        clone = exporter._clone_with_style_attributes(layer, stratum_name="Fm_A")
        names = [f.name() for f in clone.fields()]
        self.assertIn("stroke_color", names)
        self.assertIn("fill_color", names)
        self.assertIn("stroke_width", names)
        self.assertIn("stratum_name", names)

    def test_an_unreadable_style_keeps_the_defaults_and_is_logged(self):
        layer = MagicMock()
        layer.name.return_value = "broken"
        symbol = layer.renderer.return_value.symbol.return_value
        for method in (symbol.color, symbol.width, symbol.opacity):
            method.side_effect = RuntimeError("gone")
        with patch.object(exporter, "log_info") as log:
            attrs = exporter._extract_layer_style_attrs(layer)
        self.assertEqual(attrs, ("#333333", "#14b8a6", 0.5, "broken", 1.0))
        messages = [call.args[0] for call in log.call_args_list]
        self.assertEqual(len(messages), 3)
        for what, message in zip(("colour or stroke", "width", "opacity"), messages):
            self.assertIn(f"default {what} for 'broken' (RuntimeError: gone)", message)

    def test_a_polygon_outline_width_failure_is_not_reported_as_colour_only(self):
        layer = MagicMock()
        layer.name.return_value = "poly"
        layer.geometryType.return_value = exporter.QgsWkbTypes.PolygonGeometry
        symbol = layer.renderer.return_value.symbol.return_value
        symbol.color.return_value.name.return_value = "#112233"
        symbol.symbolLayerCount.return_value = 1
        outline = symbol.symbolLayer.return_value
        outline.strokeColor.return_value.name.return_value = "#445566"
        outline.strokeWidth.side_effect = RuntimeError("gone")
        symbol.opacity.return_value = 1.0
        with patch.object(exporter, "log_info") as log:
            attrs = exporter._extract_layer_style_attrs(layer)
        self.assertEqual(attrs, ("#445566", "#112233", 0.5, "poly", 1.0))
        log.assert_called_once()
        self.assertIn("default colour or stroke for 'poly'", log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
