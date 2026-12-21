# -*- coding: utf-8 -*-
"""The boundary model against synthetic folds with a known surface (seeds are fixed)."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api as base  # noqa: E402,F401  (starts QGIS)
import fold_synth as fs  # noqa: E402

from geol_route_mapper.core.models import boundary as boundary_module  # noqa: E402
from geol_route_mapper.core.models import get_model  # noqa: E402

GX, GY = fs.eval_grid(40)


def surface_error(fold, rows, integration, smoothness="standard"):
    params = {
        "outcrops": rows, "target_boundary": "A/B",
        "smoothness": smoothness, "integration": integration,
    }
    model = get_model("boundary")
    model.validate(params)
    boundary_module.clear_cache()
    z = model.surface_at(params, list(zip(GX, GY)))
    return fs.error_metrics(fold, rows, z, GX, GY), model.diagnose(params)


class TestFoldSynthetic(unittest.TestCase):
    def test_boundary_points_lie_on_the_true_line_and_attitudes_away_from_it(self):
        fold = fs.Fold("anticline", 3000.0)
        rows, _ = fs.make_rows(fold, "uniform")
        for x, y, z, strike, dip, kind, label in rows:
            gap = float(fold.delta(x, y))
            if kind == "boundary":
                self.assertAlmostEqual(gap, 0.0, places=3)
                self.assertIsNone(strike)
            else:
                self.assertGreaterEqual(abs(gap), fs.ATTITUDE_GAP_M)
                self.assertEqual(label, "A" if gap > 0 else "B")
        self.assertEqual(sum(1 for r in rows if r[5] == "attitude"), 25)

    def test_a_plane_is_recovered_exactly_by_both_integrations(self):
        fold = fs.Fold("plane")
        for distribution in ("uniform", "biased"):
            rows, _ = fs.make_rows(fold, distribution)
            for integration in ("line", "poisson"):
                metrics, _ = surface_error(fold, rows, integration)
                self.assertLess(metrics["all"]["max"], 0.05, (distribution, integration))

    def test_gentle_fold_with_evenly_spread_readings_favours_line_over_poisson(self):
        fold = fs.Fold("anticline", 3000.0)
        rows, _ = fs.make_rows(fold, "uniform")
        line, check = surface_error(fold, rows, "line")
        poisson, _ = surface_error(fold, rows, "poisson")
        self.assertLess(line["all"]["rmse"], 14.0)
        self.assertLess(line["near_boundary"]["rmse"], 13.0)
        self.assertLess(poisson["all"]["rmse"], 25.0)
        self.assertLess(line["all"]["rmse"], poisson["all"]["rmse"])
        self.assertTrue(check["side_check"]["judged"])
        self.assertEqual(check["side_check"]["reversed"], [])

    def test_a_few_readings_on_one_side_cannot_rebuild_a_fold(self):
        fold = fs.Fold("anticline", 3000.0)
        rows, _ = fs.make_rows(fold, "biased")
        for integration in ("line", "poisson"):
            metrics, _ = surface_error(fold, rows, integration)
            self.assertGreater(metrics["all"]["rmse"], 40.0, integration)

    def test_hull_helpers(self):
        hull = fs.convex_hull([(0, 0), (10, 0), (10, 10), (0, 10), (5, 5)])
        inside = fs.inside_hull(hull, np.array([5.0, 20.0]), np.array([5.0, 5.0]))
        self.assertEqual(list(inside), [True, False])


if __name__ == "__main__":
    unittest.main()
