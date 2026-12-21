# -*- coding: utf-8 -*-
"""The unconformity demo set on the Matsumoto DEM: the old contacts are cut by U (planned and, if asked, run)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api_operations as ops  # noqa: E402
from test_api_operations import ApiTestCase, no_dialogs  # noqa: E402

from qgis.core import QgsRasterLayer  # noqa: E402

TESTDATA = os.path.join(os.path.dirname(__file__), "..", "..", "testdata_matsumoto")
DEM = os.path.join(TESTDATA, "dem_detail", "dem_test_1m_6676.tif")
CSV = os.path.join(TESTDATA, "samples", "outcrops_unconformity_demo.csv")
STRAT = {
    "units": [{"label": u} for u in ("Y1", "Y2", "P", "Q", "R")],
    "contacts": [
        {"label": "Y1/Y2", "units": ["Y1", "Y2"]},
        {"label": "U", "units": ["Y2", "P"], "relation": "unconformable", "priority": 1},
        {"label": "P/Q", "units": ["P", "Q"]},
        {"label": "Q/R", "units": ["Q", "R"]},
    ],
}


@unittest.skipUnless(os.path.exists(CSV) and os.path.exists(DEM), "testdata_matsumoto is not next to the plugin")
class TestUnconformityDemo(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.dem = QgsRasterLayer(DEM, "dem_test_1m")
        self.assertTrue(self.dem.isValid())
        self.project.addMapLayer(self.dem)
        self.dock = self.plugin.dock_widget
        with no_dialogs():
            self.assert_ok(self.api.import_outcrops(path=CSV, dem="dem_test_1m"))
        self.dock.set_stratigraphy(STRAT)

    def test_the_file_fills_the_table_and_the_plan_cuts_the_old_contacts(self):
        self.assertEqual(self.dock.cv_table.rowCount(), 38)
        with no_dialogs():
            plan = self.assert_ok(self.api.plan_stratigraphy_model(dem="dem_test_1m"))
        self.assertTrue(plan["runnable"], plan)
        self.assertEqual(
            sorted((c["target"], c["by"], c["side"]) for c in plan["cuts"]),
            [("P/Q", "U", "below"), ("Q/R", "U", "below"), ("Y1/Y2", "U", "above")],
        )

    @unittest.skipUnless(os.environ.get("GRM_SLOW_TESTS"), "a run on the 2 km, 1 m DEM takes about a minute; set GRM_SLOW_TESTS=1")
    def test_a_run_cuts_the_old_contacts_where_they_lie_above_u(self):
        with no_dialogs():
            result = self.assert_ok(self.api.run_stratigraphy_model(dem="dem_test_1m", smoothness="local", save_json=False))
        share = {c["label"]: c["eroded_share"] for c in result["contacts"]}
        print("ERODED", share, result.get("warnings"))
        self.assertGreater(share["P/Q"], 0.05)
        self.assertGreater(share["Q/R"], 0.0)
        self.assertEqual(share["Y1/Y2"], 0.0)
