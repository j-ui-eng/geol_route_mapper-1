# -*- coding: utf-8 -*-
"""Flat trial groups and the trial list."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_patch import patch_ui  # noqa: E402
import test_asset_features  # noqa: E402,F401  (starts QGIS, sets sys.path)

from qgis.core import QgsProject, QgsVectorLayer  # noqa: E402

from geol_route_mapper.core import structure_modeler as sm  # noqa: E402
from geol_route_mapper.core import trial_groups  # noqa: E402


def add_trial(number, model="Monoclinic"):
    layer = QgsVectorLayer("LineString?crs=EPSG:6676", f"l{number}", "memory")
    return sm.register_hypothesis_group(f"Trial_{number:02d}_{model}", layer, None)


class TestTrialGroups(unittest.TestCase):
    def setUp(self):
        self.project = QgsProject.instance()
        self.project.clear()
        self.addCleanup(self.project.clear)
        self.root = self.project.layerTreeRoot()

    def names(self):
        return [g.name() for g in trial_groups.list_trials(self.root)]

    def test_trials_are_flat_and_above_the_basemap(self):
        self.root.addGroup("Basemap")
        for number in (2, 1):
            group = add_trial(number)
            self.assertIs(group.parent(), self.root)
        self.assertEqual(self.names(), ["Trial_01_Monoclinic", "Trial_02_Monoclinic"])
        self.assertEqual(self.root.children()[-1].name(), "Basemap")
        self.assertIn("Trial_02_Monoclinic", trial_groups.all_group_names(self.root))

    def test_legacy_model_groups_are_listed_and_cleaned_up(self):
        legacy = self.root.addGroup("Model_Fold")
        legacy.addGroup("Trial_01_Fold")
        add_trial(2, "Fold")
        self.assertEqual(self.names(), ["Trial_01_Fold", "Trial_02_Fold"])
        trial_groups.remove_trial(trial_groups.list_trials(self.root)[0])
        self.assertIsNone(self.root.findGroup("Model_Fold"))

    def test_remove_trial_removes_its_layers(self):
        trial_groups.remove_trial(add_trial(1, "Fold"))
        self.assertEqual(len(self.project.mapLayers()), 0)

    def test_dock_list_selection_and_delete(self):
        from qgis.PyQt.QtWidgets import QMessageBox

        from geol_route_mapper.ui import main_dock

        dock = main_dock.GeolRouteMapperDockWidget(MagicMock())
        first, second = add_trial(1), add_trial(2)
        add_trial(3, "Custom")
        dock.sync_hypothesis_groups(active_group_name=second.name())
        tree = dock.st_hyp_tree
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertTrue(second.isVisible() and not first.isVisible())
        self.assertGreaterEqual(dock.st_model_name.findText("Custom"), 0)

        tree.setCurrentItem(tree.topLevelItem(0))
        self.assertTrue(first.isVisible() and not second.isVisible())
        self.assertEqual(dock._active_trial_group(), first.name())

        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            dock._on_delete_hypothesis()
        self.assertEqual(len(self.names()), 3)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dock._on_delete_hypothesis()
        self.assertEqual(len(self.names()), 2)
        self.assertEqual(tree.topLevelItemCount(), 2)


if __name__ == "__main__":
    unittest.main()
