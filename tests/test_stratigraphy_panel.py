# -*- coding: utf-8 -*-
"""The "層・境界" panel, the row filter, the trial-reload guard and the stratigraphy API."""

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api_operations as ops  # noqa: E402  (starts QGIS)
from test_api_operations import ApiTestCase, no_dialogs  # noqa: E402
import test_coordinates_and_trials as coords  # noqa: E402

from qgis.core import QgsProject  # noqa: E402
from qgis.PyQt.QtWidgets import QTableWidgetItem  # noqa: E402

from geol_route_mapper.core import stratigraphy as sg  # noqa: E402
from geol_route_mapper.core.trials import load_trial_json  # noqa: E402
from geol_route_mapper.ui.extra_tools import TRIAL_KEY  # noqa: E402

ROWS = (
    {0: "-43795", 1: "28000", 2: "905", 6: "boundary", 7: "A/B"},
    {0: "-43195", 1: "28300", 2: "905", 3: "30", 4: "20", 6: "boundary", 7: "A/B"},
    {0: "-43695", 1: "28400", 2: "910", 3: "30", 4: "20", 6: "attitude", 7: "A"},
    {0: "-43395", 1: "27900", 2: "930", 3: "32", 4: "21", 6: "attitude", 7: "B"},
    {0: "-43595", 1: "27800", 2: "925", 6: "attitude", 7: "B"},
)


class PanelCase(unittest.TestCase):
    setUp = coords.TestDockLatLon.setUp  # 100 x 100 DEM, z = 900 + column

    def dock(self, rows=ROWS):
        from qgis.gui import QgsMapCanvas

        from geol_route_mapper.ui import main_dock

        canvas = QgsMapCanvas()
        canvas.setDestinationCrs(self.dem.crs())
        iface = MagicMock()
        iface.mapCanvas.return_value = canvas
        dock = main_dock.GeolRouteMapperDockWidget(iface)
        dock.st_dem_combo.setLayer(self.dem)
        dock.st_coord_mode.setCurrentIndex(1)
        self.addCleanup(QgsProject.instance().clear)
        for cells in rows:
            dock._append_row(cells)
        return dock

    @staticmethod
    def column(table, index):
        return [table.item(r, index).text() for r in range(table.rowCount())]


class TestPanel(PanelCase):
    def test_it_starts_closed_and_opens_when_the_table_has_labels(self):
        empty = self.dock(rows=())
        self.assertTrue(empty.st_strat_box.isCollapsed())
        self.assertEqual(empty.st_units_table.rowCount(), 0)
        dock = self.dock()
        self.assertFalse(dock.st_strat_box.isCollapsed())

    def test_units_and_contacts_follow_the_table_with_counts(self):
        dock = self.dock()
        self.assertEqual(self.column(dock.st_units_table, 1), ["A", "B"])
        self.assertEqual(self.column(dock.st_units_table, 2), ["0", "1"])  # B: one place-only row
        self.assertEqual(self.column(dock.st_units_table, 3), ["1", "1"])
        self.assertEqual(self.column(dock.st_contacts_table, 0), ["A/B"])
        self.assertEqual((dock.st_contacts_table.item(0, 3).text(), dock.st_contacts_table.item(0, 4).text()), ("1", "1"))
        self.assertEqual(dock.st_contacts_table.item(0, 5).text(), "なし")
        dock._append_row({0: "-43500", 1: "28100", 2: "930", 3: "40", 4: "10", 6: "attitude", 7: "C"})
        self.assertEqual(self.column(dock.st_units_table, 1), ["A", "B", "C"])  # a new label is added, never removed
        dock.cv_table.item(dock.cv_table.rowCount() - 1, 7).setText("")
        self.assertEqual(self.column(dock.st_units_table, 1), ["A", "B", "C"])

    def test_moving_a_unit_changes_the_order_and_the_project_copy(self):
        dock = self.dock()
        dock.st_units_table.selectRow(1)
        dock.st_unit_up.click()
        self.assertEqual(self.column(dock.st_units_table, 1), ["B", "A"])
        self.assertEqual([u["label"] for u in dock.stratigraphy()["units"]], ["B", "A"])
        self.assertEqual([u["label"] for u in sg.load_from_project(QgsProject.instance())["units"]], ["B", "A"])
        dock.st_unit_up.click()  # stays at the top
        self.assertEqual(self.column(dock.st_units_table, 1), ["B", "A"])

    def test_changing_a_relation_sets_a_cutting_order_only_for_unconformity_and_fault(self):
        dock = self.dock()
        combo, spin = dock.st_contacts_table.cellWidget(0, 1), dock.st_contacts_table.cellWidget(0, 2)
        self.assertEqual((combo.currentData(), spin.value(), spin.isEnabled()), ("conformable", 0, False))
        combo.setCurrentIndex(combo.findData("fault"))
        combo, spin = dock.st_contacts_table.cellWidget(0, 1), dock.st_contacts_table.cellWidget(0, 2)
        self.assertEqual((combo.currentData(), spin.value(), spin.isEnabled()), ("fault", 1, True))
        spin.setValue(4)
        self.assertEqual(dock.stratigraphy()["contacts"][0]["priority"], 4)
        combo = dock.st_contacts_table.cellWidget(0, 1)
        combo.setCurrentIndex(combo.findData("none"))
        self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], "none")
        self.assertEqual(dock.stratigraphy()["contacts"][0]["priority"], 0)
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ["整合", "不整合", "断層", "境界なし"])
        self.assertIn("線は引かない", combo.itemData(combo.findData("none"), 3))

    def test_a_shared_cutting_order_is_warned_about_until_it_is_fixed(self):
        dock = self.dock(rows=())
        self.assertTrue(dock.st_priority_warning.isHidden())
        dock.set_stratigraphy(
            {
                "units": [{"label": "A"}, {"label": "B"}, {"label": "C"}],
                "contacts": [
                    {"label": "A/B", "relation": "unconformable", "priority": 3},
                    {"label": "B/C", "relation": "fault", "priority": 3},
                    {"label": "A/C", "relation": "conformable"},
                ],
            }
        )
        text = dock.st_priority_warning.text()
        self.assertFalse(dock.st_priority_warning.isHidden())
        for expected in ("切断順 3", "A/B", "B/C"):
            self.assertIn(expected, text)
        self.assertNotIn("A/C", text)
        dock.st_contacts_table.cellWidget(1, 2).setValue(4)  # the fault is cut later
        self.assertTrue(dock.st_priority_warning.isHidden())
        self.assertEqual(dock.st_priority_warning.text(), "")
        dock.st_contacts_table.cellWidget(1, 2).setValue(3)  # and back again
        self.assertFalse(dock.st_priority_warning.isHidden())
        combo = dock.st_contacts_table.cellWidget(1, 1)
        combo.setCurrentIndex(combo.findData("conformable"))  # a contact that no longer cuts is no clash
        self.assertTrue(dock.st_priority_warning.isHidden())
        combo.setCurrentIndex(combo.findData("fault"))  # its number comes back as 1, not 3: still no clash
        self.assertTrue(dock.st_priority_warning.isHidden())

    def test_a_contact_shows_a_trial_once_one_was_made_for_it(self):
        dock = self.dock()
        group = QgsProject.instance().layerTreeRoot().addGroup("Trial_01_AB")
        group.setCustomProperty(TRIAL_KEY, json.dumps({"params": {"target_boundary": "A/B"}}))
        dock._refresh_stratigraphy()
        self.assertEqual(dock.st_contacts_table.item(0, 5).text(), "あり")
        self.assertTrue(dock.stratigraphy_report()["contacts"][0]["has_trial"])

    def test_the_project_gives_the_stratigraphy_back_when_it_is_opened(self):
        dock = self.dock()
        dock.set_stratigraphy(sg.set_relation(dock.stratigraphy(), "A/B", "unconformable", 7))
        path = os.path.join(self.tmp, "strat.qgz")
        self.assertTrue(QgsProject.instance().write(path))
        dock.set_stratigraphy(sg.empty())
        self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], "conformable")  # merged back from the table
        self.assertTrue(QgsProject.instance().read(path))
        contact = dock.stratigraphy()["contacts"][0]
        self.assertEqual((contact["relation"], contact["priority"]), ("unconformable", 7))

    def test_the_entry_dialog_offers_the_registered_labels(self):
        dock = self.dock(rows=())
        dock.set_stratigraphy({"units": [{"label": "A"}, {"label": "B"}], "contacts": [{"label": "A/B"}]})
        seen = {}

        class Stop(Exception):
            pass

        def fake(_parent, _memory, labels, _z, _where):
            seen["labels"] = list(labels)
            raise Stop

        with patch("geol_route_mapper.ui.outcrop_picker.OutcropEntryDialog", side_effect=fake):
            with self.assertRaises(Stop):
                dock._add_clicked_outcrop("-43500", "28000", 930.0)
        self.assertEqual(seen["labels"], ["A", "B", "A/B"])


class TestRowFilter(PanelCase):
    def test_rows_are_hidden_not_removed_and_numbers_stay(self):
        dock = self.dock()
        table = dock.cv_table
        before = [dock._cell(r, 7) for r in range(5)]
        combo = dock.st_row_filter
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ["すべて", "層 A", "層 B", "境界 A/B"])
        combo.setCurrentIndex(combo.findData("B"))
        self.assertEqual([table.isRowHidden(r) for r in range(5)], [True, True, True, False, False])
        self.assertEqual([dock._cell(r, 7) for r in range(5)], before)
        dock.cv_table.setItem(4, 3, QTableWidgetItem("33"))
        dock.cv_table.setItem(4, 4, QTableWidgetItem("22"))
        rows = dock._read_boundary_outcrops()  # messages and Outcrops_ use these table row numbers
        self.assertEqual([r[-1] for r in rows], [1, 2, 3, 4, 5])
        combo.setCurrentIndex(combo.findData("A/B"))
        self.assertEqual([table.isRowHidden(r) for r in range(5)], [False, False, True, True, True])
        combo.setCurrentIndex(0)
        self.assertFalse(any(table.isRowHidden(r) for r in range(table.rowCount())))

    def test_a_filter_for_a_label_that_is_gone_falls_back_to_all(self):
        dock = self.dock()
        dock.st_row_filter.setCurrentIndex(dock.st_row_filter.findData("B"))
        dock._clear_table()
        dock.set_stratigraphy(sg.empty())
        self.assertIsNone(dock.st_row_filter.currentData())


class TestReloadGuard(PanelCase):
    def trial(self, relation="fault"):
        rows = [[-43795, 28000, 905, None, None, "boundary", "A/B"], [-43695, 28400, 910, 30, 20, "attitude", "A"], [-43395, 27900, 930, 32, 21, "attitude", "B"]]
        strat = sg.set_relation(sg.infer(sg.triples_from_rows(rows)), "A/B", relation, 3)
        return {
            "mode": "boundary", "crs": "EPSG:6676", "contour_interval": 10.0, "stratigraphy": strat,
            "params": {"outcrops": rows, "target_boundary": "A/B", "attitude_labels": ["A", "B"]},
        }

    def test_a_trial_with_another_stratigraphy_asks_and_cancel_changes_nothing(self):
        dock = self.dock()
        before_rows = dock._data_row_count()
        with patch.object(dock, "_ask_stratigraphy_policy", return_value=None) as ask:
            with patch.object(dock, "_confirm_table_replace", return_value=True):
                self.assertFalse(dock._apply_trial_data_to_ui(self.trial()))
        ask.assert_called_once()
        self.assertEqual(dock._data_row_count(), before_rows)
        self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], "conformable")

    def test_keep_and_replace_from_the_dialog(self):
        dock = self.dock()
        for answer, relation in (("keep", "conformable"), ("replace", "fault")):
            dock.set_stratigraphy(sg.empty())  # the table's labels come back, all conformable
            with patch.object(dock, "_ask_stratigraphy_policy", return_value=answer), patch.object(dock, "_confirm_table_replace", return_value=True):
                self.assertTrue(dock._apply_trial_data_to_ui(self.trial()))
            self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], relation, answer)

    def test_no_question_when_nothing_differs_or_nothing_is_set(self):
        dock = self.dock(rows=())
        with patch.object(dock, "_ask_stratigraphy_policy") as ask:
            self.assertTrue(dock._apply_trial_data_to_ui(self.trial()))  # the panel had none: take the trial's
            self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], "fault")
            self.assertTrue(dock._apply_trial_data_to_ui(self.trial(), table_policy="append"))  # same: no question
        ask.assert_not_called()

    def test_the_api_policies_never_open_a_dialog(self):
        dock = self.dock()
        for policy, relation in (("keep", "conformable"), ("replace", "fault")):
            dock.set_stratigraphy(sg.empty())
            with patch.object(dock, "_ask_stratigraphy_policy") as ask:
                dock._apply_trial_data_to_ui(self.trial(), table_policy="append", stratigraphy_policy=policy)
            ask.assert_not_called()
            self.assertEqual(dock.stratigraphy()["contacts"][0]["relation"], "fault" if policy == "replace" else "conformable")


class TestStratigraphyApi(ApiTestCase):
    ROWS = [
        [100, 100, 150, None, None, "boundary", "A/B"],
        [150, 100, 175, 0, 20, "attitude", "A"],
        [50, 100, 130, 0, 20, "attitude", "B"],
    ]

    def run_model(self):
        return self.api.run_boundary_model(dem="TestDEM", outcrops=self.ROWS, contour_interval=20.0, model_name="S")

    def test_describe_lists_the_new_operations_and_the_policy(self):
        operations = self.assert_ok(self.api.describe())["operations"]
        self.assertIn("get_stratigraphy", operations)
        self.assertIn("set_stratigraphy", operations)
        policy = operations["reload_trial"]["args"]["stratigraphy_policy"]
        self.assertEqual((policy["default"], policy["allowed"]), ("keep", ["keep", "replace"]))

    def test_set_then_get_is_json_and_counts_the_table(self):
        with no_dialogs():
            self.assert_json(self.api.get_stratigraphy())
            result = self.assert_ok(self.api.set_stratigraphy(
                units=[{"label": "B"}, {"label": "A", "colour": "#112233"}],
                contacts=[{"label": "A/B", "relation": "fault", "priority": 2}, {"label": "F1", "relation": "none"}],
            ))
        self.assert_json(result)
        self.assertEqual([u["label"] for u in result["units"]], ["B", "A"])
        self.assertEqual(result["units"][1]["colour"], "#112233")
        self.assertEqual([(c["label"], c["relation"], c["priority"], c["has_trial"]) for c in result["contacts"]],
                         [("A/B", "fault", 2, False), ("F1", "none", 0, False)])
        self.assertEqual(self.assert_ok(self.api.get_state())["stratigraphy"]["contacts"][0]["relation_text"], "断層")

    def test_wrong_input_is_refused_in_japanese_and_nothing_changes(self):
        self.assert_ok(self.api.set_stratigraphy(units=[{"label": "A"}], contacts=[]))
        failed = self.assert_failed(self.api.set_stratigraphy(units=[{"label": "A"}, {"label": "A"}]), "invalid_argument")
        self.assertIn("重複", failed["message"])
        self.assert_failed(self.api.set_stratigraphy(units=[{"label": "A"}], contacts=[{"label": "A/B", "relation": "fault", "priority": 0}]), "invalid_argument")
        self.assertEqual([u["label"] for u in self.assert_ok(self.api.get_stratigraphy())["units"]], ["A"])

    def test_a_run_records_the_stratigraphy_and_reload_follows_the_policy(self):
        with no_dialogs():
            result = self.assert_ok(self.run_model())
            saved = load_trial_json(result["json_path"])
            self.assertEqual(saved["schema_version"], 4)
            self.assertEqual([u["label"] for u in saved["stratigraphy"]["units"]], ["A", "B"])
            self.assert_ok(self.api.set_stratigraphy(
                units=[{"label": "B"}, {"label": "A"}],
                contacts=[{"label": "A/B", "relation": "unconformable", "priority": 1}],
            ))
            kept = self.assert_ok(self.api.reload_trial(json_path=result["json_path"]))
            self.assert_json(kept)
            self.assertEqual((kept["stratigraphy_policy"], kept["stratigraphy_differs"]), ("keep", True))
            self.assertEqual(self.api.get_stratigraphy()["contacts"][0]["relation"], "unconformable")
            replaced = self.assert_ok(self.api.reload_trial(json_path=result["json_path"], stratigraphy_policy="replace"))
            self.assertEqual(replaced["stratigraphy_policy"], "replace")
            state = self.api.get_stratigraphy()
            self.assertEqual(state["contacts"][0]["relation"], "conformable")
            self.assertEqual([u["label"] for u in state["units"]], ["A", "B"])
            self.assertTrue(state["contacts"][0]["has_trial"])
            self.assert_failed(self.api.reload_trial(json_path=result["json_path"], stratigraphy_policy="ask"), "invalid_argument")


if __name__ == "__main__":
    unittest.main()
