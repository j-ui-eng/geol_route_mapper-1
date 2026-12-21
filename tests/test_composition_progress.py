# -*- coding: utf-8 -*-
"""The progress callback and the cancel of a composition: nothing is left behind."""

import glob
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_composition as tc  # noqa: E402  (starts QGIS)
from test_api_operations import no_dialogs  # noqa: E402

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from geol_route_mapper.core.composition import CompositionCancelled  # noqa: E402
from geol_route_mapper.ui import composition_panel  # noqa: E402


class FakeDialog:
    """A QProgressDialog that is cancelled once ``cancel_at`` contacts are done (None: never)."""

    cancel_at = None
    seen = []

    def __init__(self, *args):
        self.value = 0

    def setWindowTitle(self, *_): pass
    def setWindowModality(self, *_): pass
    def setMinimumDuration(self, *_): pass
    def setMaximum(self, *_): pass
    def setLabelText(self, text): FakeDialog.seen.append(text)
    def close(self): pass
    def reset(self): pass
    def deleteLater(self): pass

    def setValue(self, value):
        self.value = value

    def wasCanceled(self):
        return FakeDialog.cancel_at is not None and self.value >= FakeDialog.cancel_at


def work_dirs():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "geol_comp_*")))


class TestProgress(tc.CompositionCase):
    def setUp(self):
        super().setUp()
        self.load(tc.fs.UnconformityCase())
        self.layers_before = len(self.project.mapLayers())

    def test_progress_is_reported_per_contact_and_a_false_stops_before_anything_is_saved(self):
        calls = []
        with no_dialogs():
            self.dock.run_composition_for(self.dem, save_json=False, smoothness="local", progress=lambda *a: calls.append(a[:2]) or True)
        self.assertEqual(calls, [(0, 4), (1, 4), (2, 4), (3, 4)])
        self.assertIsNotNone(self.project.layerTreeRoot().findGroup("Composite_01"))
        files_before, dirs_before = sorted(os.listdir(self.out)), work_dirs()
        layers = len(self.project.mapLayers())
        with no_dialogs(), self.assertRaises(CompositionCancelled):
            self.dock.run_composition_for(self.dem, smoothness="local", progress=lambda done, total, text: done < 2)
        self.assertIsNone(self.project.layerTreeRoot().findGroup("Composite_02"))
        self.assertEqual(len(self.project.mapLayers()), layers)
        self.assertEqual((sorted(os.listdir(self.out)), work_dirs()), (files_before, dirs_before))
        self.assertEqual(sorted(n for n in os.listdir(self.dock._trials_dir()) if n.startswith("composition_")) if os.path.isdir(self.dock._trials_dir()) else [], [])

    def click(self, cancel_at):
        FakeDialog.cancel_at, FakeDialog.seen = cancel_at, []
        with patch.object(composition_panel, "QProgressDialog", FakeDialog), patch.object(
            self.dock, "_confirm_composition", return_value=True
        ):
            self.dock._on_compose_clicked()
        self.assertIsNone(QApplication.overrideCursor())

    def test_the_button_shows_progress_and_a_cancel_says_so_and_adds_nothing(self):
        self.click(cancel_at=2)
        self.assertIn("中止", self.dock.st_status.text())
        self.assertIsNone(self.project.layerTreeRoot().findGroup("Composite_01"))
        self.assertEqual(len(self.project.mapLayers()), self.layers_before)
        self.assertTrue(FakeDialog.seen and "境界" in FakeDialog.seen[0])
        self.assertTrue(self.dock.st_compose_btn.isEnabled() and self.dock.st_recompose_btn.isEnabled())
        self.click(cancel_at=None)
        self.assertTrue(self.dock.st_compose_btn.isEnabled() and self.dock.st_recompose_btn.isEnabled())
        self.assertIsNotNone(self.project.layerTreeRoot().findGroup("Composite_01"))
        self.assertIn("Composite_01", self.dock.st_status.text())


if __name__ == "__main__":
    unittest.main()
