# -*- coding: utf-8 -*-
"""Combined contour options (detailed + colour) and ImportDialog empty-result state."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_contour_colours as colours  # noqa: E402  (starts QGIS)
import test_contour_detail as detail  # noqa: E402

from qgis.PyQt import sip  # noqa: E402

from geol_route_mapper.ui.import_dialog import ImportDialog  # noqa: E402


class CombinedContourOptionsTest(unittest.TestCase):
    setUp = detail.DetailedContourTest.setUp
    _contours = detail.DetailedContourTest._contours

    def test_detailed_with_custom_colour_keeps_vertices_and_class_styles(self):
        thinned = self._contours(aux_interval=1)
        coloured = self._contours(aux_interval=1, colour=colours.BLUE)
        combined = self._contours(aux_interval=1, detailed=True, colour=colours.BLUE)

        self.assertGreater(detail._vertices(combined), detail._vertices(thinned))
        self.assertEqual(
            [colours._symbol(layer) for layer in combined],
            [colours._symbol(layer) for layer in coloured],
        )


class ImportDialogEmptyTest(unittest.TestCase):
    def test_empty_evaluation_hides_reasons_and_warns(self):
        dialog = ImportDialog(None, ["x", "y"], {}, lambda _fields: ([], []))
        self.addCleanup(sip.delete, dialog)
        self.assertTrue(dialog.reasons.isHidden())
        self.assertEqual(
            dialog.summary.text(),
            "読み込める点がありません（除外 0 点）。列の割り当てを確認してください。",
        )


if __name__ == "__main__":
    unittest.main()
