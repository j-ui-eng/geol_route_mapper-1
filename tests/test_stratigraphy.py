# -*- coding: utf-8 -*-
"""Stratigraphy data (core), its place in the trial file (schema v4), and the project copy."""

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api as base  # noqa: E402,F401  (starts QGIS)
import fold_synth as fs  # noqa: E402

from qgis.core import QgsProject  # noqa: E402

from geol_route_mapper.core import stratigraphy as sg  # noqa: E402
from geol_route_mapper.core.trials import load_trial_json, normalize_trial_data, save_trial_json  # noqa: E402

TRIPLES = [
    ("attitude", "A", True), ("attitude", "B", True), ("attitude", "C", False), ("attitude", "D", True),
    ("boundary", "A/B", False), ("boundary", "B/C", True), ("boundary", "D/A", False), ("boundary", "F1", False),
]


class TestInference(unittest.TestCase):
    def test_every_label_becomes_a_unit_or_a_contact_and_all_are_conformable(self):
        result = sg.infer(TRIPLES)
        self.assertEqual([(u["label"], u["order"]) for u in result["units"]], [("A", 0), ("B", 1), ("C", 2), ("D", 3)])
        self.assertEqual([c["label"] for c in result["contacts"]], ["A/B", "D/A", "B/C", "F1"])
        self.assertTrue(all(c["relation"] == "conformable" and c["priority"] == 0 for c in result["contacts"]))

    def test_a_contact_may_join_units_that_are_not_neighbours_and_a_fault_id_has_no_units(self):
        by_label = {c["label"]: c for c in sg.infer(TRIPLES)["contacts"]}
        self.assertEqual(by_label["D/A"]["units"], ["D", "A"])
        self.assertEqual(by_label["F1"]["units"], [])
        sg.normalise(sg.infer(TRIPLES))  # and it is valid as it is

    def test_a_contact_adds_the_units_it_names_even_without_attitudes(self):
        result = sg.infer([("boundary", "X/Y", False)])
        self.assertEqual([u["label"] for u in result["units"]], ["X", "Y"])

    def test_merging_keeps_what_is_set_and_adds_only_what_is_new(self):
        current = sg.normalise({
            "units": [{"label": "B"}, {"label": "A", "colour": "#112233"}],
            "contacts": [{"label": "A/B", "relation": "fault", "priority": 3}],
        })
        merged = sg.merge_labels(current, [("attitude", "C", True), ("boundary", "B/C", False), ("boundary", "A/B", False)])
        self.assertEqual([u["label"] for u in merged["units"]], ["B", "A", "C"])
        self.assertEqual(merged["units"][1]["colour"], "#112233")
        self.assertEqual([(c["label"], c["relation"], c["priority"]) for c in merged["contacts"]], [("A/B", "fault", 3), ("B/C", "conformable", 0)])
        self.assertEqual(sg.merge_labels(merged, TRIPLES[:0]), merged)

    def test_rows_of_a_trial_give_triples_with_and_without_attitudes(self):
        rows = [[0, 0, 0, None, None, "boundary", "A/B", 1], [0, 0, 0, 30, 20, "attitude", "A", 2]]
        self.assertEqual(sg.triples_from_rows(rows), [("boundary", "A/B", False), ("attitude", "A", True)])
        params = {"outcrops": rows, "target_boundary": "A/B", "attitude_labels": ["A", "B"]}
        self.assertEqual([u["label"] for u in sg.from_params(params)["units"]], ["A", "B"])


class TestChecks(unittest.TestCase):
    def test_orders_are_renumbered_and_contact_units_are_filled_from_the_name(self):
        result = sg.normalise({"units": [{"label": "B", "order": 5}, {"label": "A", "order": 2}], "contacts": [{"label": "A/B"}]})
        self.assertEqual([(u["label"], u["order"]) for u in result["units"]], [("A", 0), ("B", 1)])
        self.assertEqual(result["contacts"][0]["units"], ["A", "B"])

    def test_relations_can_be_written_in_japanese(self):
        result = sg.normalise({"units": [{"label": "A"}, {"label": "B"}], "contacts": [{"label": "A/B", "relation": "不整合", "priority": 2}]})
        self.assertEqual(result["contacts"][0]["relation"], "unconformable")

    def test_wrong_values_are_refused_with_a_reason(self):
        units = [{"label": "A"}, {"label": "B"}]
        cases = {
            "重複": {"units": [{"label": "A"}, {"label": "A"}]},
            "「/」は使えません": {"units": [{"label": "A/B"}]},
            "#RRGGBB": {"units": [{"label": "A", "colour": "red"}]},
            "関係「x」は使えません": {"units": units, "contacts": [{"label": "A/B", "relation": "x"}]},
            "1〜99": {"units": units, "contacts": [{"label": "A/B", "relation": "fault", "priority": 0}]},
            "優先順位は 0": {"units": units, "contacts": [{"label": "A/B", "relation": "none", "priority": 2}]},
            "整数": {"units": units, "contacts": [{"label": "A/B", "priority": 1.5}]},
            "先に層を登録": {"units": [{"label": "A"}], "contacts": [{"label": "A/B"}]},
            "合いません": {"units": units, "contacts": [{"label": "A/B", "units": ["A", "C"]}]},
            "2 層まで": {"units": units + [{"label": "C"}], "contacts": [{"label": "F1", "units": ["A", "B", "C"]}]},
            "境界「A/B」が重複": {"units": units, "contacts": [{"label": "A/B"}, {"label": "A/B"}]},
        }
        for part, value in cases.items():
            with self.assertRaisesRegex(ValueError, part):
                sg.normalise(value)
        with self.assertRaisesRegex(ValueError, "形で渡して"):
            sg.normalise([])

    def test_moving_units_keeps_orders_in_a_row_and_stops_at_the_ends(self):
        strat = sg.infer(TRIPLES)
        moved = sg.move_unit(strat, "C", -2)
        self.assertEqual([(u["label"], u["order"]) for u in moved["units"]], [("C", 0), ("A", 1), ("B", 2), ("D", 3)])
        self.assertEqual([u["label"] for u in sg.move_unit(strat, "A", -5)["units"]], ["A", "B", "C", "D"])
        self.assertEqual([u["label"] for u in sg.move_unit(strat, "D", 9)["units"]], ["A", "B", "C", "D"])
        with self.assertRaises(KeyError):
            sg.move_unit(strat, "Z", 1)

    def test_changing_a_relation_fixes_the_priority(self):
        strat = sg.infer(TRIPLES)
        fault = sg.set_relation(strat, "D/A", "fault")
        self.assertEqual([c["priority"] for c in fault["contacts"] if c["label"] == "D/A"], [1])
        back = sg.set_relation(fault, "D/A", "整合")
        self.assertEqual([c["priority"] for c in back["contacts"] if c["label"] == "D/A"], [0])
        sg.normalise(fault)

    def test_outcrops_are_counted_by_place_only_and_with_attitude(self):
        counts = sg.count_outcrops(sg.infer(TRIPLES), TRIPLES + [("attitude", "A", False), ("attitude", "A", True)])
        self.assertEqual(counts["units"]["A"], {"positions": 1, "attitudes": 2})
        self.assertEqual(counts["units"]["C"], {"positions": 1, "attitudes": 0})
        self.assertEqual(counts["contacts"]["B/C"], {"positions": 0, "attitudes": 1})

    def test_text_round_trip_and_an_unusable_text_gives_an_empty_one(self):
        strat = sg.set_relation(sg.infer(TRIPLES), "A/B", "unconformable", 4)
        self.assertEqual(sg.from_text(sg.to_text(strat)), strat)
        for text in ("", "not json", '{"units": 3}'):
            self.assertEqual(sg.from_text(text), sg.empty())

    def test_the_project_keeps_it_as_a_variable(self):
        project = QgsProject.instance()
        project.clear()
        strat = sg.set_relation(sg.infer(TRIPLES), "A/B", "fault", 2)
        sg.save_to_project(project, strat)
        self.assertEqual(sg.load_from_project(project), strat)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "p.qgz")
        self.assertTrue(project.write(path))
        project.clear()
        self.assertEqual(sg.load_from_project(project), sg.empty())
        self.assertTrue(project.read(path))
        self.assertEqual(sg.load_from_project(project), strat)
        project.clear()


class TestDuplicatePriorities(unittest.TestCase):
    @staticmethod
    def contacts(*items):
        return {"units": [], "contacts": [{"label": l, "relation": r, "priority": p, "units": []} for l, r, p in items]}

    def test_only_cutting_contacts_that_share_a_number_are_listed(self):
        found = sg.duplicate_priorities(
            self.contacts(("A/B", "unconformable", 2), ("F1", "fault", 2), ("F2", "fault", 5), ("B/C", "conformable", 2), ("C/D", "none", 2))
        )
        self.assertEqual(found, [(2, ["A/B", "F1"])])

    def test_a_stale_number_on_a_conformable_contact_is_no_clash(self):
        self.assertEqual(sg.duplicate_priorities(self.contacts(("A/B", "unconformable", 4), ("B/C", "conformable", 4))), [])
        self.assertEqual(sg.duplicate_priorities(sg.empty()), [])


class TestTrialFile(unittest.TestCase):
    @staticmethod
    def boundary_params():
        rows, _ = fs.make_rows(fs.Fold("anticline", 3000.0), "uniform")
        return {"outcrops": rows, "target_boundary": "A/B", "attitude_labels": ["A", "B"]}

    def test_older_files_get_the_stratigraphy_inferred_from_every_label(self):
        for version in (None, 2, 3):
            data = {"mode": "boundary", "params": self.boundary_params(), "contour_interval": 10.0}
            if version:
                data["schema_version"] = version
            result = normalize_trial_data(data)
            self.assertEqual(result["schema_version"], 4)
            self.assertEqual([u["label"] for u in result["stratigraphy"]["units"]], ["A", "B"])
            self.assertEqual([(c["label"], c["relation"]) for c in result["stratigraphy"]["contacts"]], [("A/B", "conformable")])

    def test_a_plane_has_an_empty_stratigraphy(self):
        data = {"mode": "planar", "params": {"x0": 0.0, "y0": 0.0, "z0": 900.0, "strike_deg": 30.0, "dip_deg": 20.0}}
        self.assertEqual(normalize_trial_data(data)["stratigraphy"], sg.empty())

    def test_a_stored_stratigraphy_is_kept_and_survives_save_and_load(self):
        strat = sg.set_relation(sg.infer(TRIPLES), "D/A", "fault", 5)
        data = {"mode": "boundary", "params": self.boundary_params(), "stratigraphy": strat}
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = save_trial_json(data, trials_dir=folder, trial_index=1)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema_version"], 4)
        loaded = load_trial_json(path)
        self.assertEqual(loaded["stratigraphy"], strat)
        self.assertEqual(loaded["stratigraphy"]["contacts"][1]["units"], ["D", "A"])

    def test_an_unusable_stored_stratigraphy_is_refused_by_name(self):
        data = {"mode": "boundary", "params": self.boundary_params(), "stratigraphy": {"units": [{"label": "A"}, {"label": "A"}]}}
        with self.assertRaisesRegex(ValueError, "試行 JSON の層序が不正です"):
            normalize_trial_data(data)


if __name__ == "__main__":
    unittest.main()
