# -*- coding: utf-8 -*-
"""Names a survey area may not take, the dirty flag of the chosen area, a moved basemap."""

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_area_basemaps import _contours  # noqa: E402
from test_area_import import SQUARE, _polygons  # noqa: E402
from test_survey_areas import RECT, _AreaCase  # noqa: E402  (starts QGIS)

from qgis.core import QgsProject  # noqa: E402

from geol_route_mapper.core import areas  # noqa: E402
from geol_route_mapper.core import basemap_generator as bg  # noqa: E402
from geol_route_mapper.ui import area_library  # noqa: E402

LONG = "a" * (areas.MAX_NAME_LENGTH + 1)
REFUSED = ("north（共有）", "Contours_Only", "Streams_Roads", LONG)


class TestNameGuards(_AreaCase):
    def test_names_that_cannot_be_used(self):
        for name in REFUSED:
            self.assertIsNotNone(areas.name_error(name), name)
            for shared in (False, True):
                with self.assertRaises(ValueError):
                    areas.save_area(name, (1, 2, 3, 4), "EPSG:6676", shared=shared)
        self.assertEqual(areas.list_areas(), [])
        for name in ("north", "（共有）の沢", "Contours_Only_2", "a" * areas.MAX_NAME_LENGTH):
            self.assertIsNone(areas.name_error(name), name)

    def test_registering_says_why_and_saves_nothing(self):
        for name in REFUSED:
            with patch.object(area_library.QInputDialog, "getText", return_value=(name, True)), \
                    patch.object(area_library.QInputDialog, "getItem") as asked, \
                    patch.object(area_library, "notify_user") as told:
                self.dock._complete_area_registration((RECT, "EPSG:6676"), None)
            asked.assert_not_called()
            self.assertEqual(told.call_args[0][2], areas.name_error(name))
        self.assertEqual(areas.list_areas(), [])

    def test_import_skips_them_with_the_reason_and_takes_the_rest(self):
        layer = _polygons([(name, SQUARE) for name in REFUSED] + [("ok", SQUARE)])
        answers = [(area_library.SCOPES[0], True)]
        with patch.object(area_library.QInputDialog, "getItem", side_effect=answers), \
                patch.object(area_library, "notify_user") as told:
            added = self.dock._import_areas(layer)
        self.assertEqual(added, ["ok"])
        self.assertEqual(self._names(), ["ok"])
        message = told.call_args_list[0][0][2]
        self.assertIn(f"{len(REFUSED)} 件は取り込みませんでした", message)
        self.assertNotIn(LONG, message)

    def test_a_renamed_import_stays_within_the_limit(self):
        name = "b" * areas.MAX_NAME_LENGTH
        areas.save_area(name, (1, 2, 3, 4), "EPSG:6676")
        answers = [(area_library.SCOPES[0], True), (area_library.CONFLICT_CHOICES[0], True)]
        with patch.object(area_library.QInputDialog, "getItem", side_effect=answers), \
                patch.object(area_library, "notify_user"):
            added = self.dock._import_areas(_polygons([(name, SQUARE)]))
        self.assertEqual(added, ["b" * (areas.MAX_NAME_LENGTH - 2) + "_2"])

    def test_an_area_stored_before_the_limits_is_still_read(self):
        stored = {name: {"extent": [1, 2, 3, 4], "crs": "EPSG:6676"} for name in REFUSED}
        QgsProject.instance().writeEntry(areas.SCOPE, areas.KEY, json.dumps(stored))
        self.dock._reload_areas()
        self.assertEqual(sorted(self._names()), sorted(REFUSED))
        self.assertEqual(areas.take_notices(), [])
        self.dock._select_area(LONG)
        self.assertEqual(self.dock.area_combo.currentText(), LONG)


class TestChosenAreaDirty(_AreaCase):
    def _choose(self, label):
        """As a click in the list does."""
        index = self.dock.area_combo.findText(label)
        self.dock.area_combo.setCurrentIndex(index)
        self.dock.area_combo.activated.emit(index)

    def test_choosing_no_area_asks_to_save(self):
        self.dock.add_area("north", (RECT, "EPSG:6676"), shared=False)
        QgsProject.instance().setDirty(False)
        self._choose(area_library.NO_AREA)
        self.assertTrue(QgsProject.instance().isDirty())

    def test_choosing_the_shown_item_again_changes_nothing(self):
        QgsProject.instance().setDirty(False)
        self._choose(area_library.NO_AREA)
        self.assertFalse(QgsProject.instance().isDirty())

    def test_deleting_the_chosen_shared_area_asks_to_save(self):
        self.dock.add_area("north", (RECT, "EPSG:6676"), shared=True)
        QgsProject.instance().setDirty(False)
        yes = area_library.QMessageBox.Yes
        with patch.object(area_library.QMessageBox, "question", return_value=yes):
            self.dock._on_remove_area()
        self.assertTrue(QgsProject.instance().isDirty())


class TestMovedBasemap(unittest.TestCase):
    def test_a_basemap_moved_into_another_group_leaves_no_empty_group(self):
        project = QgsProject()
        root = project.layerTreeRoot()
        for name in (None, "Basemap_north"):
            folder = root.addGroup(f"kept {name}")
            first = bg.create_basemap_groups(_contours(), project=project, name=name)
            folder.insertChildNode(0, first.clone())
            root.removeChildNode(first)
            bg.create_basemap_groups(_contours(), project=project, name=name)
            expected = 0 if name is None else 1  # an area's basemap keeps its place
            self.assertEqual(len(folder.children()), expected, name)


if __name__ == "__main__":
    unittest.main()
