# -*- coding: utf-8 -*-
"""NoData click warning, road skip, and export format choices."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_patch import patch_ui  # noqa: E402
import test_persistence_and_picking as base  # noqa: E402  (starts QGIS)

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from geol_route_mapper.core import basemap_generator, roads  # noqa: E402


class NoDataClickTest(unittest.TestCase):
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def test_click_outside_the_dem_warns_and_leaves_elevation_alone(self):
        _, dock = self._dock()
        messages = []
        with patch_ui("notify_user", lambda *a, **k: messages.append(a[2])):
            dock._start_pick()
            messages.clear()  # the "click on the map" hint
            before = dock._data_row_count()
            dock._on_pick_clicked(QgsPointXY(0, 0))  # far outside the DEM
        self.assertEqual(dock._data_row_count(), before)
        self.assertEqual(len(messages), 1)
        self.assertIn("範囲外", messages[0])

    def test_click_on_a_valid_cell_does_not_warn(self):
        _, dock = self._dock()
        from geol_route_mapper.core.outcrop_entry import build_entry

        fake_dialog = MagicMock()
        fake_dialog.exec_.return_value = 1  # QDialog.Accepted
        fake_dialog.entry = build_entry("attitude", "A", "30/40", 950.0)
        with patch_ui("notify_user") as notify, patch(
            "geol_route_mapper.ui.outcrop_picker.OutcropEntryDialog", return_value=fake_dialog
        ):
            dock._start_pick()
            notify.reset_mock()  # the "click on the map" hint
            dock._on_pick_clicked(QgsPointXY(-43495, 28000))
        notify.assert_not_called()
        self.assertEqual(dock._cell(0, 2), "950.00")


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
            fetch_roads=True
        )

    def test_basemap_continues_without_roads_when_the_file_picker_is_cancelled(self):
        QgsProject.instance().layerTreeRoot().clear()
        folder = tempfile.mkdtemp(prefix="geol_base_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        picker = MagicMock(return_value="")
        with patch.object(
            roads, "_query_overpass", side_effect=roads.OverpassError("down")
        ), patch.object(
            roads, "fetch_gsi_roads", side_effect=OSError("offline")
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
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        picker = MagicMock(return_value=os.path.join(folder, "missing.geojson"))
        with patch.object(
            roads, "_query_overpass", side_effect=roads.OverpassError("down")
        ), patch.object(roads, "fetch_gsi_roads", side_effect=OSError("x")):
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
        for item in dock._export_leaf_items():
            name = item.text(0).split("] ", 1)[1]  # "[ベクタ] name"
            item.setCheckState(0, Qt.Checked if name in names else Qt.Unchecked)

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
            self.addCleanup(shutil.rmtree, out, ignore_errors=True)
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
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        dock.ex_geojson_dir.setText(out)
        self._tick(dock, set())
        with patch_ui("notify_user") as notify:
            dock._on_export_vector()
        self.assertEqual(os.listdir(out), [])
        self.assertIn("選ばれていません", notify.call_args[0][2])

    def test_mbtiles_gets_the_chosen_path_and_zoom_range(self):
        _, dock = self._dock()
        mb_dir = tempfile.mkdtemp(prefix="geol_mb_")
        self.addCleanup(shutil.rmtree, mb_dir, ignore_errors=True)
        path = os.path.join(mb_dir, "out.mbtiles")
        dock.ex_mbtiles_path.setText(path)
        dock.ex_z_min.setValue(13)
        dock.ex_z_max.setValue(16)
        self._layer("drawn")
        self._tick(dock, {"drawn"})
        with patch_ui("export_to_mbtiles") as export, patch_ui("write_mbtiles_attribution"), patch_ui(
            "notify_user"
        ):
            dock._on_export_mbtiles()
        args, kwargs = export.call_args
        self.assertEqual(args[0], path)
        self.assertEqual((kwargs["min_zoom"], kwargs["max_zoom"]), (13, 16))
        self.assertEqual([l.name() for l in kwargs["layers"]], ["drawn"])


if __name__ == "__main__":
    unittest.main()
