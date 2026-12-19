# -*- coding: utf-8 -*-
"""NoData click warning, road skip, and export format choices."""

import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_patch import patch_ui  # noqa: E402
import test_persistence_and_picking as base  # noqa: E402  (starts QGIS)

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from geol_route_mapper.core import basemap_generator  # noqa: E402


class NoDataClickTest(unittest.TestCase):
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def test_click_outside_the_dem_warns_and_leaves_elevation_alone(self):
        _, dock = self._dock()
        messages = []
        with patch_ui("notify_user", lambda *a, **k: messages.append(a[2])):
            dock._start_point_pick("planar")
            messages.clear()  # the "click on the map" hint
            before = dock.pl_z0.value()
            dock._on_point_clicked(QgsPointXY(0, 0))  # far outside the DEM
        self.assertEqual(dock.pl_z0.value(), before)
        self.assertEqual(len(messages), 1)
        self.assertIn("NoData", messages[0])
        self.assertIn("手入力", messages[0])

    def test_click_on_a_valid_cell_does_not_warn(self):
        _, dock = self._dock()
        with patch_ui("notify_user") as notify:
            dock._start_point_pick("planar")
            notify.reset_mock()  # the "click on the map" hint
            dock._on_point_clicked(QgsPointXY(-43495, 28000))
        notify.assert_not_called()


class RoadSkipTest(unittest.TestCase):
    setUp = base.TestPersistenceAndPicking.setUp

    @classmethod
    def setUpClass(cls):
        from processing.core.Processing import Processing
        from qgis.core import QgsApplication

        Processing.initialize()
        registry = QgsApplication.processingRegistry()
        if registry.providerById("gdal") is None:
            from processing.algs.gdal.GdalAlgorithmProvider import GdalAlgorithmProvider

            registry.addProvider(GdalAlgorithmProvider())

    def _options(self):
        return basemap_generator.BasemapOptions(
            extract_streams=False, hillshade=False, fetch_roads=True
        )

    def test_basemap_continues_without_roads_when_the_file_picker_is_cancelled(self):
        QgsProject.instance().layerTreeRoot().clear()
        folder = tempfile.mkdtemp(prefix="geol_base_")
        picker = MagicMock(return_value="")
        with patch.object(
            basemap_generator, "_query_overpass", side_effect=basemap_generator.OverpassError("down")
        ), patch.object(
            basemap_generator, "fetch_gsi_roads", side_effect=OSError("offline")
        ):
            result = basemap_generator.generate_basemap(
                self.dem, self._options(), folder, road_picker=picker
            )
        picker.assert_called_once()
        self.assertTrue(result.roads_missing)
        names = [n.name() for n in QgsProject.instance().layerTreeRoot().children()]
        self.assertIn("Basemap", names)

    def test_picked_road_file_is_used(self):
        # Not cancelled: the next step receives the path (here it is invalid, so no roads).
        folder = tempfile.mkdtemp(prefix="geol_base_")
        picker = MagicMock(return_value=os.path.join(folder, "missing.geojson"))
        with patch.object(
            basemap_generator, "_query_overpass", side_effect=basemap_generator.OverpassError("down")
        ), patch.object(basemap_generator, "fetch_gsi_roads", side_effect=OSError("x")):
            result = basemap_generator.generate_basemap(
                self.dem, self._options(), folder, road_picker=picker
            )
        picker.assert_called_once()
        self.assertTrue(result.roads_missing)


class ExportChoiceTest(unittest.TestCase):
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def _tick(self, dock, names):
        dock._refresh_export_list()
        for i in range(dock.ex_layer_list.count()):
            item = dock.ex_layer_list.item(i)
            item.setCheckState(Qt.Checked if item.text() in names else Qt.Unchecked)

    def _layer(self, name):
        layer = QgsVectorLayer("Point?crs=EPSG:6676&field=id:integer", name, "memory")
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(-43495, 28000)))
        feature.setAttributes([1])
        layer.dataProvider().addFeatures([feature])
        QgsProject.instance().addMapLayer(layer)
        return layer

    def test_geojson_and_flatgeobuf_write_only_the_ticked_layers(self):
        _, dock = self._dock()
        self._layer("keep_me")
        self._layer("skip_me")
        for driver, ext in (("GeoJSON", ".geojson"), ("FlatGeobuf", ".fgb")):
            out = tempfile.mkdtemp(prefix="geol_exp_")
            dock.ex_geojson_dir.setText(out)
            dock.ex_vector_format.setCurrentText(driver)
            self._tick(dock, {"keep_me"})
            with patch_ui("notify_user"):
                dock._on_export_vector()
            written = sorted(os.listdir(out))
            self.assertEqual(len(written), 1, (driver, written))
            self.assertTrue(written[0].endswith(ext), written)
            self.assertIn("keep_me", written[0])

    def test_nothing_ticked_writes_nothing_and_says_so(self):
        _, dock = self._dock()
        self._layer("a_layer")
        out = tempfile.mkdtemp(prefix="geol_exp_")
        dock.ex_geojson_dir.setText(out)
        self._tick(dock, set())
        with patch_ui("notify_user") as notify:
            dock._on_export_vector()
        self.assertEqual(os.listdir(out), [])
        self.assertIn("選ばれていません", notify.call_args[0][2])

    def test_mbtiles_gets_the_chosen_path_and_zoom_range(self):
        _, dock = self._dock()
        path = os.path.join(tempfile.mkdtemp(prefix="geol_mb_"), "out.mbtiles")
        dock.ex_mbtiles_path.setText(path)
        dock.ex_z_min.setValue(13)
        dock.ex_z_max.setValue(16)
        with patch_ui("export_to_mbtiles") as export, patch_ui("write_mbtiles_attribution"), patch_ui(
            "notify_user"
        ):
            dock._on_export_mbtiles()
        args, kwargs = export.call_args
        self.assertEqual(args[0], path)
        self.assertEqual((kwargs["min_zoom"], kwargs["max_zoom"]), (13, 16))


if __name__ == "__main__":
    unittest.main()
