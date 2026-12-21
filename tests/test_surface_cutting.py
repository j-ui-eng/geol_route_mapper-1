# -*- coding: utf-8 -*-
"""Cutting of contact surfaces by unconformities and faults, against synthetic truth."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api as base  # noqa: E402,F401  (starts QGIS; sets the import path)
import fold_synth as fs  # noqa: E402

from geol_route_mapper.core import surface_cutting as sc  # noqa: E402
from geol_route_mapper.core.models import boundary as boundary_module  # noqa: E402
from geol_route_mapper.core.models import get_model  # noqa: E402

X, Y, TERRAIN = fs.cut_grid()


def model_fit(smoothness="local", integration="line"):
    """``fit`` for ``compose`` that runs the real boundary model."""
    model = get_model("boundary")

    def fit(label, rows, labels):
        params = {"outcrops": rows, "target_boundary": label, "attitude_labels": labels,
                  "smoothness": smoothness, "integration": integration}
        model.validate(params)

        def at(x, y):
            boundary_module.clear_cache()
            z = model.surface_at(params, list(zip(np.ravel(x), np.ravel(y))))
            return np.asarray(z, float).reshape(np.shape(x))

        return at
    return fit


def stratigraphy(contacts, units="YPQ"):
    return {
        "units": [{"label": u, "order": i, "colour": None} for i, u in enumerate(units)],
        "contacts": [
            {"label": label, "relation": relation, "priority": priority, "units": list(parts)}
            for label, relation, priority, parts in contacts
        ],
    }


class TestPlan(unittest.TestCase):
    CONTACTS = [("Y/P", "unconformable", 2, "YP"), ("P/Q", "conformable", 0, "PQ"), ("F1", "fault", 1, "")]

    def plan(self, contacts=None, units="YPQ", **kwargs):
        return sc.plan_cuts(stratigraphy(contacts or self.CONTACTS, units), **kwargs)

    def test_an_older_fault_is_cut_by_the_unconformity_and_does_not_divide_it(self):
        plan = self.plan()
        self.assertEqual(plan["errors"], [])
        self.assertIn({"target": "F1", "by": "Y/P", "side": "below"}, plan["cuts"])
        self.assertIn({"target": "P/Q", "by": "Y/P", "side": "below"}, plan["cuts"])
        self.assertEqual([s for s in plan["splits"] if s["target"] == "Y/P"], [])
        self.assertEqual([s["target"] for s in plan["splits"]], ["P/Q"])  # P/Q existed when F1 broke

    def test_a_newer_fault_divides_the_unconformity_and_what_lies_above_it(self):
        contacts = [("Y/P", "unconformable", 1, "YP"), ("P/Q", "conformable", 0, "PQ"),
                    ("F1", "fault", 2, ""), ("Z/Y", "conformable", 0, "ZY")]
        plan = self.plan(contacts, units="ZYPQ")
        self.assertEqual(plan["errors"], [])
        self.assertEqual(sorted(s["target"] for s in plan["splits"]), ["P/Q", "Y/P", "Z/Y"])
        self.assertEqual([c for c in plan["cuts"] if c["target"] == "F1"], [])  # a later event is not cut

    def test_a_conformable_contact_above_a_later_unconformity_is_not_divided_by_an_earlier_fault(self):
        contacts = [("Y/P", "unconformable", 2, "YP"), ("F1", "fault", 1, ""), ("Z/Y", "conformable", 0, "ZY")]
        plan = self.plan(contacts, units="ZYPQ")
        self.assertEqual([s for s in plan["splits"] if s["target"] == "Z/Y"], [])

    def test_a_stale_priority_on_a_conformable_contact_changes_nothing(self):
        contacts = [("Y/P", "unconformable", 1, "YP"), ("P/Q", "conformable", 7, "PQ"), ("Z/Y", "conformable", 9, "ZY")]
        plan = self.plan(contacts, units="ZYPQ")
        self.assertEqual(plan["errors"], [])
        sides = {c["target"]: c["side"] for c in plan["cuts"]}
        self.assertEqual(sides, {"P/Q": "below", "Z/Y": "above"})

    def test_a_contact_between_two_unconformities_is_masked_by_both(self):
        contacts = [("Y/P", "unconformable", 2, "YP"), ("Q/R", "unconformable", 1, "QR"), ("P/Q", "conformable", 0, "PQ")]
        plan = self.plan(contacts, units="YPQR")
        self.assertEqual(plan["errors"], [])
        self.assertEqual(sorted((c["target"], c["by"], c["side"]) for c in plan["cuts"] if c["target"] == "P/Q"),
                         [("P/Q", "Q/R", "above"), ("P/Q", "Y/P", "below")])

    def test_wrong_stratigraphy_is_refused_in_the_plan_not_in_normalise(self):
        cases = {
            "重複": [("U", "unconformable", 1, "YP"), ("F1", "fault", 1, "")],
            "2 つの層を分ける": [("U", "unconformable", 1, "Y")],
            "またいでいます": [("U", "unconformable", 1, "YP"), ("X/Y", "conformable", 0, "YP")],
            "上下を判定できません": [("U", "unconformable", 1, "YP"), ("F9", "conformable", 0, "")],
            "切断順が小さくなっています": [("U", "unconformable", 2, "YP"), ("V", "unconformable", 1, "ZY")],
        }
        for part, contacts in cases.items():
            errors = self.plan(contacts, units="ZYPQ")["errors"]
            self.assertTrue(any(part in e for e in errors), (part, errors))
        with self.assertRaisesRegex(ValueError, "重複"):
            sc.compose(TERRAIN, X, Y, [], stratigraphy(cases["重複"]), lambda *a: None)

    def test_none_is_skipped_and_an_overturned_contact_is_left_out_with_a_warning(self):
        contacts = self.CONTACTS + [("A/B", "none", 0, "YP")]
        plan = self.plan(contacts, reversed_labels=["F1"])
        self.assertEqual((plan["skipped"], plan["excluded"]), (["A/B"], ["F1"]))
        self.assertTrue(plan["warnings"])
        self.assertEqual([c for c in plan["cuts"] if c["target"] == "F1"], [])
        self.assertEqual(plan["faults"], [])


class TestMasks(unittest.TestCase):
    def test_the_fault_band_is_where_the_sign_flips_whatever_the_slope(self):
        for slope in (0.5, 3.0, 20.0):
            dz = slope * (np.arange(12)[None, :] - 5.5) + np.zeros((8, 12))
            band = sc.fault_band(dz)
            self.assertEqual(np.nonzero(band[0])[0].tolist(), [5, 6])
            self.assertEqual(int(band.sum()), 16)

    def test_eight_neighbours_close_a_diagonal_gap_and_no_data_is_ignored(self):
        dz = np.array([[1.0, -1.0], [-1.0, 1.0]])
        self.assertEqual(int(sc.fault_band(dz, 4).sum()), 4)
        dz = np.array([[1.0, np.nan], [np.nan, -1.0]])
        self.assertEqual(int(sc.fault_band(dz, 4).sum()), 0)  # no finite pair across an edge
        self.assertEqual(int(sc.fault_band(dz, 8).sum()), 2)  # the diagonal pair flips
        with self.assertRaises(ValueError):
            sc.fault_band(dz, 6)

    def test_the_unconformity_mask_follows_the_side_and_cuts_nothing_where_the_cutter_is_undefined(self):
        s, u = np.array([1.0, 2.0, 3.0]), np.array([2.0, 2.0, np.nan])
        self.assertEqual(sc.unconformity_mask(s, u, "below").tolist(), [True, True, True])
        self.assertEqual(sc.unconformity_mask(s, u, "above").tolist(), [False, True, True])

    def test_hull_membership(self):
        rows = [[0, 0], [10, 0], [10, 10], [0, 10]]
        inside = sc.inside_hull(rows, np.array([5.0, 12.0, 0.0]), np.array([5.0, 5.0, 0.0]))
        self.assertEqual(inside.tolist(), [True, False, True])
        self.assertFalse(sc.inside_hull(rows[:2], np.array([1.0]), np.array([0.0])).any())


class TestComposeWithPerfectFits(unittest.TestCase):
    """Planes on a flat terrain, fitted exactly: only the cutting logic is under test."""

    def setUp(self):
        axis = np.arange(25) * 40.0 + 20.0
        self.x, self.y = np.meshgrid(axis, axis)
        self.terrain = np.full(self.x.shape, 1000.0)
        self.planes = {
            "Y/P": lambda x, y: 1000.0 + 0.2 * (x - 500.0),
            "F1": lambda x, y: 1000.0 + 3.0 * (y - 500.0),
            "P/Q": lambda x, y: 960.0 + 0.2 * (x - 500.0),
            "Z/Y": lambda x, y: 1040.0 + 0.2 * (x - 500.0),
        }

    def rows(self, labels):
        """Each contact on both sides of the fault, with readings of its own label and of its units."""
        out = []
        for label in labels:
            for y in (300.0, 700.0):
                out.append([300.0, y, 1000.0, 0.0, 10.0, "boundary", label])
                for unit in dict.fromkeys(label.replace("/", "")):
                    out.append([320.0, y, 1000.0, 0.0, 10.0, "attitude", unit])
        return out

    def run_case(self, contacts, units):
        strat = stratigraphy(contacts, units)
        fit = lambda label, rows, labels: self.planes[label]  # noqa: E731
        return sc.compose(self.terrain, self.x, self.y, self.rows(self.planes), strat, fit)

    def test_an_older_fault_stops_at_the_unconformity_and_the_old_bed_is_cut_on_the_same_side(self):
        result = self.run_case([("Y/P", "unconformable", 2, "YP"), ("F1", "fault", 1, ""), ("P/Q", "conformable", 7, "PQ")], "YPQ")
        out = result["contacts"]
        self.assertEqual(result["warnings"], [])
        fault_kept = self.planes["F1"](self.x, self.y) <= self.planes["Y/P"](self.x, self.y)
        self.assertTrue((out["F1"]["valid"] == fault_kept).all())
        bed_kept = self.planes["P/Q"](self.x, self.y) <= self.planes["Y/P"](self.x, self.y)
        self.assertTrue((out["P/Q"]["valid"] == (bed_kept & ~out["P/Q"]["band"])).all())
        self.assertEqual(out["Y/P"]["blocks"], 1)  # the older fault does not divide the unconformity
        self.assertTrue(np.isnan(out["P/Q"]["delta_z"][~out["P/Q"]["valid"]]).all())

    def test_a_newer_fault_divides_the_unconformity_and_breaks_its_line(self):
        result = self.run_case([("Y/P", "unconformable", 1, "YP"), ("F1", "fault", 2, ""), ("Z/Y", "conformable", 0, "ZY")], "ZYP")
        out = result["contacts"]
        self.assertEqual(out["Y/P"]["blocks"], 2)
        self.assertEqual(out["Z/Y"]["blocks"], 2)
        self.assertTrue(out["Y/P"]["band"].any())
        self.assertTrue(np.isnan(out["Y/P"]["stratum"][out["Y/P"]["band"]]).all())
        self.assertFalse(out["F1"]["band"].any())  # a fault is never cut by its own band
        self.assertEqual(result["warnings"], [])

    def test_a_missing_contact_is_left_out_with_a_warning(self):
        strat = stratigraphy([("Y/P", "unconformable", 1, "YP"), ("P/Q", "conformable", 0, "PQ")], "YPQ")
        fit = lambda label, rows, labels: self.planes[label]  # noqa: E731
        result = sc.compose(self.terrain, self.x, self.y, self.rows(["Y/P"]), strat, fit)
        self.assertEqual(list(result["contacts"]), ["Y/P"])
        self.assertTrue(any("P/Q" in w for w in result["warnings"]))


class TestUnconformityCase(unittest.TestCase):
    """Two beds below an unconformity, a pair above it (noiseless, evenly spread readings)."""

    @classmethod
    def setUpClass(cls):
        cls.case = fs.UnconformityCase()
        cls.rows = cls.case.make_rows("uniform", 0)
        cls.result = sc.compose(TERRAIN, X, Y, cls.rows, cls.case.strat, model_fit("local", "line"))
        cls.metrics = fs.cut_metrics(cls.case, cls.result, X, Y, TERRAIN)

    def test_the_plan_cuts_the_old_beds_from_below_and_the_young_pair_from_above(self):
        sides = {c["target"]: c["side"] for c in self.result["plan"]["cuts"]}
        self.assertEqual(sides, {"Y1/Y2": "above", "P/Q": "below", "Q/R": "below"})

    def test_valid_and_eroded_pixels_match_the_truth_with_no_ghost_lines(self):
        for label, m in self.metrics["contacts"].items():
            self.assertLessEqual(m["mismatch"], 0.02, label)
            self.assertLessEqual(m["gap_px"], 2, label)
            self.assertEqual(m["ghosts"], 0, label)
        self.assertGreater(self.metrics["contacts"]["P/Q"]["eroded"], 0.1)  # something really is cut
        self.assertEqual(self.metrics["contacts"]["Y1/Y2"]["eroded"], 0.0)

    def test_surface_errors_are_small_where_the_surface_is_kept(self):
        limits = {"Y1/Y2": 1.0, "U": 1.0, "P/Q": 8.0, "Q/R": 20.0}
        for label, limit in limits.items():
            self.assertLess(self.metrics["contacts"][label]["rmse"], limit, label)
        self.assertGreaterEqual(self.metrics["units"], 0.98)

    def test_eroded_pixels_hold_no_line_and_the_extrapolated_share_is_reported(self):
        for label, got in self.result["contacts"].items():
            self.assertTrue(np.isnan(got["delta_z"][got["eroded"]]).all(), label)
            self.assertTrue(0.0 <= got["outside_hull_share"] <= 1.0)
        self.assertGreater(self.result["contacts"]["U"]["outside_hull_share"], 0.0)

    def test_a_noisy_poisson_run_still_has_no_ghost_lines_and_most_units_right(self):
        rows = self.case.make_rows("uniform", 0, noise=True)
        result = sc.compose(TERRAIN, X, Y, rows, self.case.strat, model_fit("smooth", "poisson"))
        metrics = fs.cut_metrics(self.case, result, X, Y, TERRAIN)
        self.assertEqual(sum(m["ghosts"] for m in metrics["contacts"].values()), 0)
        self.assertGreaterEqual(metrics["units"], 0.93)


class TestFaultCase(unittest.TestCase):
    """An anticline cut by an oblique fault with a 40 m throw."""

    @classmethod
    def setUpClass(cls):
        cls.case = fs.FaultCase()
        cls.rows = cls.case.make_rows("uniform", 0)
        cls.result = sc.compose(TERRAIN, X, Y, cls.rows, cls.case.strat, model_fit("local", "line"))
        cls.metrics = fs.cut_metrics(cls.case, cls.result, X, Y, TERRAIN)

    def test_the_fault_divides_the_contact_and_its_own_line_is_whole(self):
        out = self.result["contacts"]
        self.assertEqual(self.result["plan"]["splits"], [{"fault": "F1", "target": "A/B"}])
        self.assertEqual((out["A/B"]["blocks"], out["F1"]["blocks"]), (2, 1))
        self.assertFalse(out["F1"]["band"].any())
        self.assertEqual(self.result["warnings"], [])
        self.assertLess(self.metrics["contacts"]["F1"]["rmse"], 1.0)

    def test_the_trace_is_where_the_true_fault_is_and_lines_stop_in_the_band(self):
        self.assertLessEqual(self.metrics["fault_gap_px"], 1)
        self.assertGreaterEqual(self.metrics["band_cover"], 0.95)
        band = self.result["contacts"]["A/B"]["band"]
        self.assertTrue(band.any())
        self.assertTrue(np.isnan(self.result["contacts"]["A/B"]["delta_z"][band]).all())

    def test_the_blocks_are_fitted_apart_so_the_throw_shows(self):
        self.assertGreaterEqual(self.metrics["units"], 0.94)
        got = self.result["contacts"]["A/B"]["stratum"]
        truth = self.case.contact_z(X, Y, TERRAIN)
        raised = self.case.raised(X, Y) & self.result["contacts"]["A/B"]["valid"]
        low = ~self.case.raised(X, Y) & self.result["contacts"]["A/B"]["valid"]
        step = np.nanmean((got - truth)[raised]) - np.nanmean((got - truth)[low])
        self.assertLess(abs(step), 25.0)  # each block follows its own side, not one smooth surface

    def test_a_block_without_data_takes_the_whole_surface_and_says_so(self):
        rows = self.case.make_rows("uniform", 0, starve_raised=True)
        result = sc.compose(TERRAIN, X, Y, rows, self.case.strat, model_fit("local", "line"))
        self.assertEqual(result["contacts"]["A/B"]["blocks"], 2)
        self.assertTrue(any("全体 1 面で代用" in w and "A/B" in w for w in result["warnings"]))
        self.assertTrue(np.isfinite(result["contacts"]["A/B"]["stratum"]).any())

    def test_a_noisy_run_keeps_the_trace_within_a_pixel_of_the_true_one(self):
        rows = self.case.make_rows("uniform", 0, noise=True)
        result = sc.compose(TERRAIN, X, Y, rows, self.case.strat, model_fit("smooth", "poisson"))
        metrics = fs.cut_metrics(self.case, result, X, Y, TERRAIN)
        self.assertLessEqual(metrics["fault_gap_px"], 2)
        self.assertGreaterEqual(metrics["units"], 0.90)


if __name__ == "__main__":
    unittest.main()
