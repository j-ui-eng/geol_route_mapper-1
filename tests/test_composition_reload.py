# -*- coding: utf-8 -*-
"""Drawing a saved composition_NN.json again: the loader's refusals, the round trip, the API and the button."""

import copy
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_composition as tc  # noqa: E402  (starts QGIS)
from test_api_operations import no_dialogs  # noqa: E402

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from geol_route_mapper.core import composition  # noqa: E402
from geol_route_mapper.core.trials import next_trial_index  # noqa: E402

ROWS = [
    [100.0, 100.0, 900.0, 0.0, 10.0, "attitude", "A"],
    [200.0, 150.0, 910.0, 5.0, 12.0, "attitude", "A"],
    [300.0, 120.0, 905.0, 2.0, 11.0, "attitude", "B"],
    [400.0, 130.0, 915.0, 4.0, 10.0, "boundary", "A/B"],
]
RECORD = {
    "schema_version": 1, "kind": "composition", "composition_index": 1, "group_name": "Composite_01",
    "dem": {"name": "FoldDEM", "crs": "EPSG:6676", "size_px": [50, 50]},
    "stratigraphy": {"units": [{"label": "A"}, {"label": "B"}], "contacts": [{"label": "A/B"}]},
    "smoothness": "standard", "integration": "line", "contour_interval": 20.0,
    "outcrops": ROWS, "cuts": [],
}


def write_json(folder, name, data):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(data if isinstance(data, str) else json.dumps(data))
    return path


class TestLoader(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)

    def refused(self, data, pattern):
        path = write_json(self.tmp.name, "composition_09.json", data)
        with self.assertRaisesRegex(ValueError, pattern):
            composition.load_composition_json(path)

    def test_a_minimal_record_is_read_and_checked_fields_are_filled(self):
        record = composition.load_composition_json(write_json(self.tmp.name, "composition_01.json", RECORD))
        self.assertEqual(composition.options_of(record)["azimuth_correction_deg"], 0.0)
        self.assertEqual(len(record["outcrops"]), 4)
        self.assertEqual([c["label"] for c in record["stratigraphy"]["contacts"]], ["A/B"])

    def test_what_is_not_a_usable_record_is_refused_in_japanese(self):
        def changed(**fields):
            return {**copy.deepcopy(RECORD), **fields}

        self.refused("{not json", "壊れています")
        self.refused([], "composition）ではありません")
        self.refused(changed(kind="trial"), "composition）ではありません")
        self.refused(changed(schema_version=2), "スキーマ 2")
        self.refused({k: v for k, v in RECORD.items() if k != "outcrops"}, "outcrops")
        self.refused(changed(smoothness="rough"), "smoothness")
        self.refused(changed(integration="x"), "integration")
        self.refused(changed(contour_interval=0), "contour_interval")
        self.refused(changed(contour_interval="20"), "数値ではありません")
        self.refused(changed(outcrops=[]), "outcrops")
        self.refused(changed(outcrops=[[1, 2]]), "outcrops")
        self.refused(changed(dem={"name": "x"}), "crs")
        self.refused(changed(stratigraphy={"units": [{"label": "A"}], "contacts": [{"label": "A/B", "relation": "x"}]}), ".")
        self.refused(changed(smoothness=[]), "文字列")
        self.refused(changed(outcrops=[[1, 2, 3, None, None, 123, "A"]]), "1 行目")
        self.refused(changed(outcrops=["1234567"]), "1 行目")
        self.refused(changed(outcrops=[[float("nan"), 2, 3, None, None, "attitude", "A"]]), "1 行目")
        self.refused(changed(outcrops=[[1, 2, True, None, None, "attitude", "A"]]), "1 行目")
        self.refused(changed(dem={"crs": "EPSG:6676", "size_px": 50}), "size_px")
        self.refused(changed(dem={"crs": ""}), "crs")
        self.refused(changed(cuts=None), "cuts")
        self.refused(changed(cuts=[{"target": "A/B"}]), "cuts")
        with self.assertRaisesRegex(ValueError, "読めません"):
            composition.load_composition_json(os.path.join(self.tmp.name, "absent.json"))

    def test_a_different_dem_or_crs_is_said_in_the_warnings(self):
        record = composition.load_composition_json(write_json(self.tmp.name, "composition_01.json", RECORD))
        dem = MagicMock()
        dem.width.return_value, dem.height.return_value = 10, 10
        with patch.object(composition, "run_composition", return_value={"warnings": []}):
            result = composition.reload_composition(dem, record, "EPSG:6676", self.tmp.name, self.tmp.name)
        text = " ".join(result["warnings"])
        self.assertIn("大きさ", text)
        with self.assertRaisesRegex(ValueError, "座標系"):  # another CRS would put the outcrops in the wrong place
            composition.reload_composition(dem, record, "EPSG:6677", self.tmp.name, self.tmp.name)
        self.assertEqual(result["source_group"], "Composite_01")


class TestReload(tc.CompositionCase):
    def setUp(self):
        super().setUp()
        self.case = self.load(tc.fs.UnconformityCase())

    def made(self):
        with no_dialogs():
            return self.assert_ok(self.api.run_stratigraphy_model(dem="FoldDEM", smoothness="local", save_json=True))

    def test_the_round_trip_draws_the_same_lines_in_a_new_group_and_changes_nothing_else(self):
        first = self.made()
        rows_before = self.dock.cv_table.rowCount()
        before = self.dock.stratigraphy()
        with no_dialogs():
            again = self.assert_ok(self.api.reload_composition(composition_number=1))
        self.assertEqual((again["group_name"], again["source_group"], again["executed_by"]), ("Composite_02", "Composite_01", "api"))
        self.assertEqual(again["warnings"], first["warnings"])
        self.assertEqual(
            {c["label"]: c["eroded_share"] for c in again["contacts"]}, {c["label"]: c["eroded_share"] for c in first["contacts"]}
        )
        for label in ("P-Q", "Q-R", "Y1-Y2", "U"):
            old = tc.vertices(self.layer_named(f"Geologic_Boundary_{label}_Composite_01"))
            new = tc.vertices(self.layer_named(f"Geologic_Boundary_{label}_Composite_02"))
            self.assertEqual(len(old), len(new), label)
            self.assertTrue(all(abs(a - c) < 1e-6 and abs(b - d) < 1e-6 for (a, b), (c, d) in zip(old, new)), label)
        self.assertEqual((self.dock.cv_table.rowCount(), self.dock.stratigraphy()), (rows_before, before))
        folder = os.path.dirname(first["composition_path"])
        self.assertEqual(sorted(n for n in os.listdir(folder) if n.startswith("composition_")), ["composition_01.json"])
        self.assertEqual(self.api.list_trials()["trials"], [])
        self.assertEqual(next_trial_index(folder, []), 1)
        json.dumps(again)
        trial = self.api.reload_trial(json_path=first["composition_path"])  # a composition is no trial
        self.assertEqual((trial["ok"], trial["error_code"]), (False, "invalid_argument"))

    def test_refusals_draw_nothing_and_say_why(self):
        folder = self.dock._trials_dir()
        os.makedirs(folder, exist_ok=True)
        bad = write_json(folder, "composition_07.json", "{broken")
        for kwargs, code in (
            ({"json_path": bad}, "invalid_argument"),
            ({"json_path": os.path.join(folder, "absent.json")}, "not_found"),
            ({"composition_number": 99}, "not_found"),
            ({}, "invalid_argument"),
        ):
            result = self.api.reload_composition(**kwargs)
            self.assertEqual((result["ok"], result["error_code"]), (False, code), kwargs)
            self.assertTrue(result["message"] and result["next_action"])
        json.dumps(self.api.reload_composition())
        self.assertIsNone(self.project.layerTreeRoot().findGroup("Composite_01"))

    def test_the_operation_is_described_and_its_arguments_match(self):
        import inspect

        desc = self.api.describe()["operations"]["reload_composition"]
        parameters = [p for p in inspect.signature(type(self.api).reload_composition).parameters if p != "self"]
        self.assertEqual(sorted(desc["args"]), sorted(parameters))

    def test_the_button_draws_again_from_the_chosen_file_and_cancel_does_nothing(self):
        first = self.made()
        self.assertIn("再描画", self.dock.st_recompose_btn.text())
        with patch.object(self.dock, "_choose_composition_file", return_value=""):
            self.dock._on_reload_composition_clicked()
        self.assertIsNone(self.project.layerTreeRoot().findGroup("Composite_02"))
        with patch.object(self.dock, "_choose_composition_file", return_value=first["composition_path"]):
            self.dock._on_reload_composition_clicked()
        self.assertIsNone(QApplication.overrideCursor())
        self.assertIsNotNone(self.project.layerTreeRoot().findGroup("Composite_02"))
        self.assertIn("Composite_02", self.dock.st_status.text())
        with patch.object(self.dock, "_choose_composition_file", return_value=write_json(self.tmp.name, "composition_05.json", "{x")):
            self.dock._on_reload_composition_clicked()  # an unusable file is reported, not raised
        self.assertIsNone(QApplication.overrideCursor())
        self.assertIsNone(self.project.layerTreeRoot().findGroup("Composite_03"))


if __name__ == "__main__":
    unittest.main()
