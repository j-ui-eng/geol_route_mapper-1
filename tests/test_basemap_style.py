# -*- coding: utf-8 -*-
"""Pale grey basemap for black-and-white printing: contours and roads."""

import glob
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
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsRenderContext,
    QgsVectorLayer,
)

from geol_route_mapper.core import basemap_generator as bg  # noqa: E402
from geol_route_mapper.core import roads  # noqa: E402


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
    for rule in bg._aux_rules(layer):  # off on screen; switch on to read its style
        rule.setActive(True)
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
        self.assertEqual([rule.active() for rule in bg._aux_rules(layer)], [False])
        self.assertEqual(_kind(layer, 100.0), ("#666666", 0.30))
        self.assertEqual(_kind(layer, 50.0), ("#666666", 0.30))
        self.assertEqual(_kind(layer, 10.0), ("#999999", 0.18))
        self.assertEqual(_kind(layer, 60.0), ("#999999", 0.18))
        self.assertEqual(_kind(layer, 1.0), ("#adadad", 0.08))
        self.assertEqual(_kind(layer, 51.0), ("#adadad", 0.08))
        self.assertEqual(_kind(layer, 9.0), ("#adadad", 0.08))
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
        self.assertEqual(_kind(layer, 1.25)[0], "#adadad")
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
    def test_thin_single_line(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:6676", "r", "memory")
        roads.style_roads(layer)
        symbol = layer.renderer().symbol()
        self.assertEqual(symbol.symbolLayerCount(), 1)
        line = symbol.symbolLayer(0)
        self.assertEqual((line.color().name(), round(line.width(), 2)), ("#555555", 0.35))
        self.assertAlmostEqual(line.color().alphaF(), 0.9, places=2)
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

    def test_group_is_roads_over_contours_only_and_on_top(self):
        project = QgsProject.instance()
        project.clear()
        root = project.layerTreeRoot()
        background = QgsVectorLayer("Point?crs=EPSG:6676", "GSI 淡色地図", "memory")
        project.addMapLayer(background)  # an existing background layer comes first
        roads_layer = QgsVectorLayer("LineString?crs=EPSG:32654&field=id:integer", "Roads_OSM", "memory")
        folder = os.path.join(self.tmp, "out")
        with patch.object(bg, "fetch_osm_roads", return_value=roads_layer):
            first = bg.generate_basemap(self.dem, bg.BasemapOptions(fetch_roads=True), folder)
            first_ids = {n.layerId() for n in root.findGroup("Basemap").findLayers()}
            result = bg.generate_basemap(self.dem, bg.BasemapOptions(fetch_roads=True), folder)
        self.assertEqual(root.children()[0].name(), "Basemap")  # index 0, above the background
        group = root.findGroup("Basemap")
        names = [n.layer().name() for n in group.findLayers()]
        self.assertEqual(len(names), 2, names)
        self.assertTrue(names[0].startswith("Roads"), names)
        self.assertTrue(names[1].startswith("Contours"), names)
        self.assertFalse(result.roads_missing or first.roads_missing)
        # The first run's layers are not left behind in the project.
        self.assertTrue(first_ids.isdisjoint(project.mapLayers().keys()))
        self.assertEqual(len(project.mapLayers()), 3)  # background, roads, contours
        self.assertFalse(hasattr(bg, "generate_hillshade"))
        self.assertFalse(hasattr(bg.BasemapOptions(), "hillshade"))

    def test_basemap_goes_to_the_top_when_the_background_was_added_later(self):
        project = QgsProject.instance()
        project.clear()
        contours = bg.generate_contours(self.dem, interval=10.0, index_interval=50.0)
        bg.create_basemap_groups(contours)
        project.layerTreeRoot().addGroup("地理院地図")  # added below
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        self.assertEqual([c.name() for c in project.layerTreeRoot().children()], ["Basemap", "地理院地図"])

    def test_a_hidden_basemap_stays_hidden_when_it_is_made_again(self):
        project = QgsProject.instance()
        project.clear()
        root = project.layerTreeRoot()
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        group = root.findGroup("Basemap")
        group.setItemVisibilityChecked(False)
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        again = root.findGroup("Basemap")
        self.assertFalse(again.itemVisibilityChecked())
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        root.findGroup("Basemap").setItemVisibilityChecked(True)
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        self.assertTrue(root.findGroup("Basemap").itemVisibilityChecked())

    def test_a_hidden_layer_of_the_basemap_stays_hidden(self):
        project = QgsProject.instance()
        project.clear()
        root = project.layerTreeRoot()
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        root.findGroup("Basemap").findLayers()[0].setItemVisibilityChecked(False)
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        node = root.findGroup("Basemap").findLayers()[0]
        self.assertFalse(node.itemVisibilityChecked())

    def test_a_first_basemap_is_shown(self):
        project = QgsProject.instance()
        project.clear()
        bg.create_basemap_groups(bg.generate_contours(self.dem, interval=10.0))
        self.assertTrue(project.layerTreeRoot().findGroup("Basemap").itemVisibilityChecked())

    def test_a_contour_run_leaves_no_input_folder_behind(self):
        pattern = os.path.join(tempfile.gettempdir(), "geol_contour_input_*")
        before = set(glob.glob(pattern))
        bg.generate_contours(self.dem, interval=10.0, output_path=os.path.join(self.tmp, "c.gpkg"))
        self.assertEqual(set(glob.glob(pattern)) - before, set())

    def test_scratch_folders_are_found_and_removed_after_saving(self):
        folder = tempfile.mkdtemp(prefix="geol_contours_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        other = tempfile.mkdtemp(prefix="geol_keep_")
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        for where in (folder, other):
            open(os.path.join(where, "a.geojson"), "w", encoding="utf-8").write("{}")
        layers = [QgsVectorLayer(os.path.join(where, "a.geojson"), "x", "ogr") for where in (folder, other)]
        found = bg._scratch_folders([None, *layers])
        self.assertEqual(found, {os.path.realpath(folder)})
        layers = None
        bg._remove_folders(found)
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(os.path.exists(other))

    def test_gsi_tiles_are_removed_after_the_roads_are_read(self):
        pattern = os.path.join(tempfile.gettempdir(), "geol_gsi_*")
        before = set(glob.glob(pattern))
        extent = QgsRectangle(500000, 3900000, 500200, 3900200)
        with self.assertRaises(ValueError):
            roads.fetch_gsi_roads(extent, QgsCoordinateReferenceSystem("EPSG:32654"), download=lambda url, timeout: None)
        self.assertEqual(set(glob.glob(pattern)) - before, set())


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

        with patch.object(bg, "generate_basemap", fake), patch_ui("notify_user"):
            dock._on_generate_basemap()
        options = captured["options"]
        self.assertEqual((options.index_interval, options.contour_interval), (50.0, 10.0))
        self.assertFalse(options.aux_enabled)
        self.assertEqual(options.label_mode, bg.LABEL_MAIN)


if __name__ == "__main__":
    unittest.main()
