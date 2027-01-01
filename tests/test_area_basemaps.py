# -*- coding: utf-8 -*-
"""One basemap per survey area: ``Basemap_<area name>`` groups side by side."""

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_survey_areas import RECT, TRIANGLE, _AreaCase  # noqa: E402  (starts QGIS)
from ui_patch import patch_ui  # noqa: E402

from qgis.core import QgsGeometry, QgsProject, QgsRectangle, QgsVectorLayer  # noqa: E402

from geol_route_mapper.core import api as api_module  # noqa: E402
from geol_route_mapper.core import basemap_generator as bg  # noqa: E402
from geol_route_mapper.core import trial_groups  # noqa: E402

# Inside the test DEM, away from RECT.
ELSEWHERE = QgsRectangle(-43950, 27550, -43750, 27750)


def _layer(role, name):
    layer = QgsVectorLayer("LineString?crs=EPSG:6676&field=ELEV:double", name, "memory")
    bg.style_contour_layer(layer, role)
    return layer


def _contours():
    return [_layer("main", "Contours_10m"), _layer("aux", "Contours_1m")]


class TestAreaBasemapGroups(_AreaCase):
    def setUp(self):
        super().setUp()
        self.project = QgsProject.instance()
        self.root = self.project.layerTreeRoot()

    def _names(self):
        return [child.name() for child in self.root.children() if child.nodeType() == 0]

    def test_group_names(self):
        self.assertEqual(bg.basemap_group_name(None), "Basemap")
        self.assertEqual(bg.basemap_group_name("  "), "Basemap")
        self.assertEqual(bg.basemap_group_name("north"), "Basemap_north")

    def test_each_area_keeps_its_own_basemap(self):
        bg.create_basemap_groups(_contours(), name="Basemap_north")
        bg.create_basemap_groups(_contours(), name="Basemap_south")
        bg.create_basemap_groups(_contours())
        bg.create_basemap_groups(_contours())  # the unnamed one is still replaced
        names = self._names()
        self.assertEqual(sorted(names), ["Basemap", "Basemap_north", "Basemap_south"])
        for name in names:
            self.assertEqual(len(self.root.findGroup(name).findLayers()), 2)

    def test_the_same_area_is_replaced_in_place(self):
        north = bg.create_basemap_groups(_contours(), name="Basemap_north")
        bg.create_basemap_groups(_contours(), name="Basemap_south")
        self.root.insertGroup(0, "地理院地図")
        north.setItemVisibilityChecked(False)
        old_ids = {node.layerId() for node in north.findLayers()}
        before = self._names()
        again = bg.create_basemap_groups(_contours(), name="Basemap_north")
        self.assertEqual(self._names(), before)
        self.assertFalse(again.itemVisibilityChecked())
        self.assertTrue(old_ids.isdisjoint(self.project.mapLayers().keys()))
        self.assertEqual(len(again.findLayers()), 2)

    def test_imports_and_trials_still_go_above_area_basemaps(self):
        bg.create_basemap_groups(_contours(), name="Basemap_north")
        self.root.addGroup("地理院地図")
        trial_groups.add_import_group(self.root, "Imported")
        trial_groups.add_trial_group(self.root, "Trial_01_Planar")
        names = self._names()
        self.assertLess(names.index("Imported"), names.index("Basemap_north"))
        self.assertLess(names.index("Trial_01_Planar"), names.index("Imported"))
        self.assertLess(names.index("Basemap_north"), names.index("地理院地図"))

    def test_auxiliary_contours_are_printed_with_their_own_basemap(self):
        north, south = _contours(), _contours()
        bg.create_basemap_groups(north, name="Basemap_north")
        bg.create_basemap_groups(south, name="Basemap_south")
        drawn = bg.print_contour_layers(self.project, [north[0]], True)
        self.assertIn(north[1], drawn)
        self.assertNotIn(south[1], drawn)


def _layer_ids(group_name):
    group = QgsProject.instance().layerTreeRoot().findGroup(group_name)
    return {node.layerId() for node in group.findLayers()}


def _gpkg_names(group_name):
    group = QgsProject.instance().layerTreeRoot().findGroup(group_name)
    return {os.path.basename(node.layer().source().split("|")[0]) for node in group.findLayers()}


def _corners(rect):
    return [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]


class TestAreaBasemapRun(_AreaCase):
    def _captured_label(self):
        captured = {}

        def fake(proj_dem, options, folder, iface=None, road_picker=None):
            captured["label"] = options.group_label
            return bg.BasemapResult(timing="")

        from ui_patch import patch_ui

        with patch.object(bg, "generate_basemap", fake), patch_ui("notify_user"):
            self.dock._on_generate_basemap()
        return captured["label"]

    def test_the_chosen_area_names_the_basemap(self):
        self.dock.bm_fetch_roads.setChecked(False)
        self.dock.add_area("north", (RECT, "EPSG:6676"), shared=False)
        self.assertEqual(self._captured_label(), "north")
        self.dock._select_area("指定なし")
        self.assertEqual(self._captured_label(), "")

    def test_a_shared_area_is_named_as_the_list_shows_it(self):
        self.dock.bm_fetch_roads.setChecked(False)
        self.dock.add_area("north", (RECT, "EPSG:6676"), shared=True)
        self.assertEqual(self._captured_label(), "north（共有）")

    def test_a_polygon_area_names_its_basemap(self):
        self.dock.bm_fetch_roads.setChecked(False)
        self.dock.add_area(
            "camp", (RECT, "EPSG:6676"), shared=False, polygon=QgsGeometry.fromWkt(TRIANGLE)
        )
        self.assertEqual(self._captured_label(), "camp")

    def test_a_range_drawn_elsewhere_does_not_take_the_area_name(self):
        dock = self.dock
        dock.bm_fetch_roads.setChecked(False)
        dock.add_area("north", (RECT, "EPSG:6676"), shared=True)
        dock.bm_range.set_extent((ELSEWHERE, "EPSG:6676"))
        self.assertEqual(self._captured_label(), "")
        dock.bm_range.set_extent((RECT, "EPSG:6677"))  # the same numbers in another CRS
        self.assertEqual(dock._area_basemap_label(), "")  # (off the DEM: nothing to build)
        dock.bm_range.set_extent((RECT, "EPSG:6676"), (TRIANGLE, "EPSG:6676"))  # a polygon in it
        self.assertEqual(self._captured_label(), "")
        dock.bm_range.set_extent(None)  # the whole DEM
        self.assertEqual(self._captured_label(), "")

    def test_a_polygon_area_needs_its_own_polygon(self):
        dock = self.dock
        dock.bm_fetch_roads.setChecked(False)
        triangle = QgsGeometry.fromWkt(TRIANGLE)
        dock.add_area("camp", (RECT, "EPSG:6676"), shared=True, polygon=triangle)
        bbox = QgsRectangle(triangle.boundingBox())
        dock.bm_range.set_extent((bbox, "EPSG:6676"))  # its rectangle, without the polygon
        self.assertEqual(self._captured_label(), "")
        other = "Polygon ((-43900 27600, -43100 27600, -43100 28400, -43500 28400, -43900 27600))"
        dock.bm_range.set_extent((bbox, "EPSG:6676"), (other, "EPSG:6676"))  # same box, new shape
        self.assertEqual(self._captured_label(), "")

    def test_the_area_still_matches_after_the_range_is_saved_and_restored(self):
        dock = self.dock
        dock.bm_fetch_roads.setChecked(False)
        rect = QgsRectangle(-43800.123456789, 27700.1, -43500.3, 28000.7)
        dock.add_area("north", (rect, "EPSG:6676"), shared=False)
        dock._restore_ranges(json.loads(json.dumps(dock._range_state())))
        self.assertEqual(self._captured_label(), "north")
        # Rounding in a round trip through text is not a different range.
        nudged = QgsRectangle(
            rect.xMinimum() + 1e-9, rect.yMinimum(), rect.xMaximum(), rect.yMaximum() - 1e-9
        )
        dock.bm_range.set_extent((nudged, "EPSG:6676"))
        self.assertEqual(self._captured_label(), "north")
        dock.add_area(
            "camp", (RECT, "EPSG:6676"), shared=False, polygon=QgsGeometry.fromWkt(TRIANGLE)
        )
        dock._restore_ranges(json.loads(json.dumps(dock._range_state())))
        self.assertEqual(self._captured_label(), "camp")

    def _names(self):
        root = QgsProject.instance().layerTreeRoot()
        return sorted(child.name() for child in root.children() if child.nodeType() == 0)

    def test_drawing_elsewhere_keeps_the_basemap_of_the_area(self):
        dock = self.dock
        dock.bm_fetch_roads.setChecked(False)
        dock.add_area("north", (RECT, "EPSG:6676"), shared=False)
        with patch_ui("default_trials_dir", lambda: self.folder), patch_ui("notify_user"):
            dock._on_generate_basemap()
            north_ids = _layer_ids("Basemap_north")
            dock.bm_range.set_extent((ELSEWHERE, "EPSG:6676"))
            dock._on_generate_basemap()
        basemaps = [name for name in self._names() if name.startswith("Basemap")]
        self.assertEqual(basemaps, ["Basemap", "Basemap_north"])
        self.assertEqual(_layer_ids("Basemap_north"), north_ids)

    def test_a_project_area_and_a_shared_area_of_one_name_keep_two_basemaps(self):
        dock = self.dock
        dock.bm_fetch_roads.setChecked(False)
        dock.add_area("north", (RECT, "EPSG:6676"), shared=False)
        dock.add_area("north", (RECT, "EPSG:6676"), shared=True)
        with patch_ui("default_trials_dir", lambda: self.folder), patch_ui("notify_user"):
            dock._on_generate_basemap()  # the shared one, chosen last
            shared_ids = _layer_ids("Basemap_north（共有）")
            dock._select_area("north")
            dock._on_generate_basemap()
        basemaps = [name for name in self._names() if name.startswith("Basemap")]
        self.assertEqual(basemaps, ["Basemap_north", "Basemap_north（共有）"])
        self.assertEqual(_layer_ids("Basemap_north（共有）"), shared_ids)
        files = {name: _gpkg_names(name) for name in basemaps}
        self.assertEqual(files["Basemap_north"], {"basemap_north.gpkg"})
        self.assertEqual(files["Basemap_north（共有）"], {"basemap_north（共有）.gpkg"})

    def test_the_api_takes_the_area_name_only_for_the_area_itself(self):
        from geol_route_mapper.core.api import GeolRouteMapperAPI

        self.dock.add_area("north", (RECT, "EPSG:6676"), shared=False)
        api = GeolRouteMapperAPI(type("Plugin", (), {"dock_widget": self.dock})())
        run = dict(crs="EPSG:6676", fetch_roads=False, aux_interval=0)
        with patch.object(api_module, "default_trials_dir", lambda: self.folder):
            first = api.generate_basemap(extent=_corners(RECT), **run)
            self.assertTrue(first["ok"], first)
            north_ids = _layer_ids("Basemap_north")
            second = api.generate_basemap(extent=_corners(ELSEWHERE), **run)
            self.assertTrue(second["ok"], second)
        basemaps = [name for name in self._names() if name.startswith("Basemap")]
        self.assertEqual(basemaps, ["Basemap", "Basemap_north"])
        self.assertEqual(_layer_ids("Basemap_north"), north_ids)

    def test_the_api_extent_is_a_rectangle_so_a_polygon_area_gives_basemap(self):
        from geol_route_mapper.core.api import GeolRouteMapperAPI

        triangle = QgsGeometry.fromWkt(TRIANGLE)
        self.dock.add_area("camp", (RECT, "EPSG:6676"), shared=False, polygon=triangle)
        api = GeolRouteMapperAPI(type("Plugin", (), {"dock_widget": self.dock})())
        run = dict(crs="EPSG:6676", fetch_roads=False, aux_interval=0)
        with patch.object(api_module, "default_trials_dir", lambda: self.folder):
            result = api.generate_basemap(extent=_corners(triangle.boundingBox()), **run)
        self.assertTrue(result["ok"], result)
        basemaps = [name for name in self._names() if name.startswith("Basemap")]
        self.assertEqual(basemaps, ["Basemap"])

    def test_a_named_run_makes_its_own_group_and_file(self):
        options = bg.BasemapOptions(fetch_roads=False, group_label="north")
        result = bg.generate_basemap(self.dem, options, self.folder)
        self.assertEqual(result.group_name, "Basemap_north")
        group = QgsProject.instance().layerTreeRoot().findGroup("Basemap_north")
        self.assertIsNotNone(group)
        sources = {node.layer().source().split("|")[0] for node in group.findLayers()}
        self.assertEqual({os.path.basename(path) for path in sources}, {"basemap_north.gpkg"})
        unnamed = bg.generate_basemap(self.dem, bg.BasemapOptions(fetch_roads=False), self.folder)
        self.assertEqual(unnamed.group_name, "Basemap")
        self.assertIsNotNone(QgsProject.instance().layerTreeRoot().findGroup("Basemap_north"))


if __name__ == "__main__":
    unittest.main()
