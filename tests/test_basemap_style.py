# -*- coding: utf-8 -*-
"""Pale grey basemap for black-and-white printing: contours, hillshade, roads."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_persistence_and_picking as base  # noqa: E402  (starts QGIS)

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRenderContext,
    QgsVectorLayer,
)

from geol_route_mapper.core import basemap_generator as bg  # noqa: E402


def _contour_layer(values):
    layer = QgsVectorLayer("LineString?crs=EPSG:6676&field=ELEV:double", "c", "memory")
    features = []
    for value in values:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(1, 1)]))
        feature.setAttributes([value])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    return layer


def _kind(layer, value):
    """``(colour, width mm)`` of the symbol the renderer gives to ``ELEV = value``."""
    renderer = layer.renderer()
    renderer.startRender(QgsRenderContext(), layer.fields())
    try:
        feature = next(f for f in layer.getFeatures() if abs(f["ELEV"] - value) < 1e-9)
        symbols = renderer.symbolsForFeature(feature, QgsRenderContext())
    finally:
        renderer.stopRender(QgsRenderContext())
    return symbols[0].color().name(), symbols[0].width()


class ContourClassTest(unittest.TestCase):
    def test_three_classes_with_pale_colours_and_widths(self):
        values = [50.0, 100.0, 10.0, 60.0, 1.0, 51.0, 9.0]
        layer = _contour_layer(values)
        bg.style_contour_layer(layer, 50.0, main_interval=10.0, aux_interval=1.0)
        self.assertEqual(_kind(layer, 100.0), ("#666666", 0.30))
        self.assertEqual(_kind(layer, 50.0), ("#666666", 0.30))
        self.assertEqual(_kind(layer, 10.0), ("#999999", 0.18))
        self.assertEqual(_kind(layer, 60.0), ("#999999", 0.18))
        self.assertEqual(_kind(layer, 1.0), ("#c8c8c8", 0.08))
        self.assertEqual(_kind(layer, 51.0), ("#c8c8c8", 0.08))
        self.assertEqual(_kind(layer, 9.0), ("#c8c8c8", 0.08))
        self.assertEqual(len(layer.renderer().rootRule().children()), 3)

    def test_without_aux_there_are_two_classes(self):
        layer = _contour_layer([50.0, 10.0, 20.0])
        bg.style_contour_layer(layer, 50.0, main_interval=10.0, aux_interval=None)
        self.assertEqual(len(layer.renderer().rootRule().children()), 2)
        self.assertEqual(_kind(layer, 20.0), ("#999999", 0.18))

    def test_floating_point_error_does_not_change_the_class(self):
        # 3 * 0.1 style error: 30 m written as 29.999999999999996, 50 as 50.00000000000001.
        values = [29.999999999999996, 50.00000000000001, 100.00000000000001, 0.1 * 3 * 100]
        layer = _contour_layer(values)
        bg.style_contour_layer(layer, 50.0, main_interval=10.0, aux_interval=1.0)
        self.assertEqual(_kind(layer, 29.999999999999996)[0], "#999999")
        self.assertEqual(_kind(layer, 50.00000000000001)[0], "#666666")
        self.assertEqual(_kind(layer, 100.00000000000001)[0], "#666666")

    def test_non_integer_intervals_work(self):
        layer = _contour_layer([2.5, 5.0, 1.25, 7.5])
        bg.style_contour_layer(layer, 5.0, main_interval=2.5, aux_interval=1.25)
        self.assertEqual(_kind(layer, 5.0)[0], "#666666")
        self.assertEqual(_kind(layer, 2.5)[0], "#999999")
        self.assertEqual(_kind(layer, 1.25)[0], "#c8c8c8")
        self.assertEqual(_kind(layer, 7.5)[0], "#999999")

    def test_label_modes_follow_the_classes(self):
        layer = _contour_layer([50.0])
        bg.style_contour_layer(layer, 50.0, label_mode=bg.LABEL_INDEX, main_interval=10.0, aux_interval=1.0)
        index_filter = layer.labeling().rootRule().children()[0].filterExpression()
        bg.style_contour_layer(layer, 50.0, label_mode=bg.LABEL_MAIN, main_interval=10.0, aux_interval=1.0)
        main_filter = layer.labeling().rootRule().children()[0].filterExpression()
        self.assertIn("50.0", index_filter)
        self.assertIn("10.0", main_filter)


class RoadStyleTest(unittest.TestCase):
    def test_white_cored_casing_line(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:6676", "r", "memory")
        bg._style_roads(layer)
        symbol = layer.renderer().symbol()
        outer, inner = symbol.symbolLayer(0), symbol.symbolLayer(1)
        self.assertEqual(symbol.symbolLayerCount(), 2)
        self.assertEqual((outer.color().name(), round(outer.width(), 2)), ("#666666", 0.9))
        self.assertAlmostEqual(outer.color().alphaF(), 0.8, places=2)
        self.assertEqual((inner.color().name(), round(inner.width(), 2)), ("#ffffff", 0.45))
        self.assertEqual(inner.color().alpha(), 255)
        self.assertEqual(layer.opacity(), 1.0)


class GeneratedBasemapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from processing.core.Processing import Processing

        Processing.initialize()
        registry = QgsApplication.processingRegistry()
        if registry.providerById("gdal") is None:
            from processing.algs.gdal.GdalAlgorithmProvider import GdalAlgorithmProvider

            registry.addProvider(GdalAlgorithmProvider())
        if registry.providerById("native") is None:
            from qgis.analysis import QgsNativeAlgorithms

            registry.addProvider(QgsNativeAlgorithms())

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="geol_style_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        path = os.path.join(self.tmp, "ramp.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 120, 120, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((500000.0, 1.0, 0.0, 3900120.0, 0.0, -1.0))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(32654)
        ds.SetProjection(srs.ExportToWkt())
        ramp = np.tile(np.linspace(0.0, 120.0, 120, dtype="float32"), (120, 1))
        ds.GetRasterBand(1).WriteArray(ramp)
        ds.GetRasterBand(1).SetNoDataValue(-9999)
        ds.FlushCache()
        ds = None
        self.dem = QgsRasterLayer(path, "ramp")
        self.assertTrue(self.dem.isValid())

    def _elevations(self, layer):
        return sorted({round(f["ELEV"], 6) for f in layer.getFeatures()})

    def test_one_contour_run_at_the_smallest_interval(self):
        with_aux = bg.generate_contours(self.dem, interval=10.0, index_interval=50.0, aux_interval=1.0)
        levels = self._elevations(with_aux)
        self.assertEqual(levels[:3], [1.0, 2.0, 3.0])
        self.assertEqual(len(with_aux.renderer().rootRule().children()), 3)
        self.assertIn("1m", with_aux.name())

        without = bg.generate_contours(self.dem, interval=10.0, index_interval=50.0)
        self.assertEqual(self._elevations(without)[:3], [10.0, 20.0, 30.0])
        self.assertEqual(len(without.renderer().rootRule().children()), 2)

    def test_bad_intervals_are_refused(self):
        with self.assertRaisesRegex(ValueError, "補助曲線"):
            bg.generate_contours(self.dem, interval=10.0, aux_interval=10.0)
        with self.assertRaisesRegex(ValueError, "計曲線"):
            bg.generate_contours(self.dem, interval=10.0, index_interval=5.0)

    def test_hillshade_is_pale_by_default(self):
        layer = bg.generate_hillshade(self.dem)
        self.assertAlmostEqual(layer.renderer().opacity(), 0.18, places=3)

    def test_group_order_roads_contours_hillshade_and_no_streams(self):
        QgsProject.instance().clear()
        roads = QgsVectorLayer("LineString?crs=EPSG:32654&field=id:integer", "Roads_OSM", "memory")
        folder = os.path.join(self.tmp, "out")
        options = bg.BasemapOptions(hillshade=True, fetch_roads=True)
        with patch.object(bg, "fetch_osm_roads", return_value=roads):
            result = bg.generate_basemap(self.dem, options, folder)
        group = QgsProject.instance().layerTreeRoot().findGroup("Basemap")
        names = [n.layer().name() for n in group.findLayers()]
        self.assertEqual(len(names), 3, names)
        self.assertTrue(names[0].startswith("Roads"), names)
        self.assertTrue(names[1].startswith("Contours"), names)
        self.assertEqual(names[2], "Hillshade")
        self.assertFalse(result.roads_missing)
        self.assertFalse(hasattr(bg, "extract_streams"))
        self.assertFalse(hasattr(result, "stream_error"))


class BasemapPanelTest(unittest.TestCase):
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def test_panel_fields_and_defaults(self):
        _, dock = self._dock()
        self.assertEqual(dock.bm_index_interval.value(), 50.0)
        self.assertEqual(dock.bm_contour_interval.value(), 10.0)
        self.assertTrue(dock.bm_aux_enabled.isChecked())
        self.assertEqual(dock.bm_aux_interval.value(), 1.0)
        self.assertEqual(dock.bm_label_mode.currentData(), bg.LABEL_INDEX)
        self.assertEqual(
            [dock.bm_label_mode.itemText(i) for i in range(dock.bm_label_mode.count())],
            ["計曲線のみ", "主曲線以上", "なし"],
        )
        for removed in ("bm_extract_streams", "bm_stream_threshold", "bm_stream_min_slope"):
            self.assertFalse(hasattr(dock, removed), removed)
        dock.bm_aux_enabled.setChecked(False)
        self.assertFalse(dock.bm_aux_interval.isEnabled())

    def test_panel_passes_the_contour_options(self):
        _, dock = self._dock()
        dock.bm_fetch_roads.setChecked(False)
        dock.bm_aux_enabled.setChecked(False)
        dock.bm_label_mode.setCurrentIndex(1)
        captured = {}

        def fake(proj_dem, options, folder, iface=None, road_picker=None):
            captured["options"] = options
            return bg.BasemapResult(timing="")

        from ui_patch import patch_ui

        with patch_ui("generate_basemap", fake), patch_ui("notify_user"):
            dock._on_generate_basemap()
        options = captured["options"]
        self.assertEqual((options.index_interval, options.contour_interval), (50.0, 10.0))
        self.assertFalse(options.aux_enabled)
        self.assertEqual(options.label_mode, bg.LABEL_MAIN)


if __name__ == "__main__":
    unittest.main()
