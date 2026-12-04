# -*- coding: utf-8 -*-
"""Model groups, pruning and the hypothesis tree (T-037)."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_asset_features  # noqa: E402,F401  (starts QGIS, sets sys.path)

from qgis.core import QgsProject, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from geol_route_mapper.core import structure_modeler as sm  # noqa: E402
from geol_route_mapper.core import trial_groups  # noqa: E402


def add_trial(number, model="Monoclinic"):
    layer = QgsVectorLayer("LineString?crs=EPSG:6676", f"l{number}", "memory")
    return sm.register_hypothesis_group(
        f"Trial_{number:02d}_{model}", layer, None, model_name=model
    )


class TestTrialGroups(unittest.TestCase):
    def setUp(self):
        self.project = QgsProject.instance()
        self.project.clear()
        self.addCleanup(self.project.clear)
        self.root = self.project.layerTreeRoot()

    def names(self, model="Monoclinic"):
        return [g.name()[:8] for g in trial_groups.list_trials(self.root).get(model, [])]

    def test_nesting_pruning_and_legacy_groups(self):
        self.root.addGroup("Trial_01_Monoclinic")  # older flat layout
        for number in (2, 3, 4, 5):
            group = add_trial(number)
            self.assertEqual(group.parent().name(), "Model_Monoclinic")
        trial_groups.list_trials(self.root)["Monoclinic"][1].setCustomProperty(
            trial_groups.PINNED_KEY, True
        )
        self.assertEqual(trial_groups.prune("Monoclinic", 0), [])
        self.assertEqual(len(trial_groups.prune("Monoclinic", 2)), 1)
        # 01 is legacy, 02 is pinned, 03 was the oldest removable one.
        self.assertEqual(self.names(), ["Trial_01", "Trial_02", "Trial_04", "Trial_05"])
        self.assertEqual(len(self.project.mapLayers()), 3)
        self.assertIn("Trial_05_Monoclinic", trial_groups.all_group_names(self.root))

    def test_empty_model_group_is_removed(self):
        trial_groups.remove_trial(add_trial(1, "Fold"))
        self.assertIsNone(self.root.findGroup("Model_Fold"))
        self.assertEqual(len(self.project.mapLayers()), 0)

    def test_dock_tree_selection_pin_and_delete(self):
        from qgis.PyQt.QtWidgets import QMessageBox

        from geol_route_mapper.ui import main_dock

        dock = main_dock.GeolRouteMapperDockWidget(MagicMock())
        first, second = add_trial(1), add_trial(2)
        add_trial(3, "Custom")
        dock.sync_hypothesis_groups(active_group_name=second.name())
        tree = dock.st_hyp_tree
        self.assertEqual(tree.topLevelItemCount(), 2)
        self.assertTrue(second.isVisible() and not first.isVisible())
        self.assertGreaterEqual(dock.st_model_name.findText("Custom"), 0)

        item = tree.topLevelItem(0).child(0)
        tree.setCurrentItem(item)
        self.assertTrue(first.isVisible() and not second.isVisible())
        self.assertEqual(dock._active_trial_group(), first.name())
        item.setCheckState(2, Qt.Checked)
        self.assertTrue(trial_groups.is_pinned(first))

        tree.setCurrentItem(tree.topLevelItem(0))  # the whole model
        with patch.object(main_dock.QMessageBox, "question", return_value=QMessageBox.No):
            dock._on_delete_hypothesis()
        self.assertEqual(len(self.names()), 2)
        with patch.object(main_dock.QMessageBox, "question", return_value=QMessageBox.Yes):
            dock._on_delete_hypothesis()
        self.assertEqual(self.names(), [])
        self.assertEqual(tree.topLevelItemCount(), 1)


if __name__ == "__main__":
    unittest.main()
