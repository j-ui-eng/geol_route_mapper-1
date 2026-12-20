# -*- coding: utf-8 -*-
"""Print layout: page grid arithmetic, the generated layout, and the Tab 3 section."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_persistence_and_picking as base  # noqa: E402  (starts QGIS)

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject, QgsRectangle  # noqa: E402

from geol_route_mapper.core import print_layout as pl  # noqa: E402


class PlanPagesTest(unittest.TestCase):
    def test_paper_sizes_including_jis_b4(self):
        self.assertEqual(pl.page_size_mm("A4", False), (210.0, 297.0))
        self.assertEqual(pl.page_size_mm("A4", True), (297.0, 210.0))
        self.assertEqual(pl.page_size_mm("B4", False), (257.0, 364.0))
        self.assertEqual(pl.page_size_mm("A3", True), (420.0, 297.0))

    def test_one_page_when_it_fits(self):
        # A4 portrait, 1:5,000: the map frame is 190 x 277 mm = 950 x 1385 m.
        self.assertEqual(pl.plan_pages(900, 1300, 5000, "A4", False), (1, 1))
        self.assertEqual(pl.plan_pages(950, 1385, 5000, "A4", False), (1, 1))

    def test_grid_with_overlap(self):
        # 1000 m wide needs a second column; the 10 mm (50 m) strip is shared.
        self.assertEqual(pl.plan_pages(1000, 1000, 5000, "A4", False), (1, 2))
        # step = 950 - 50 = 900 m: 2 columns cover up to 1850 m, 3 beyond.
        self.assertEqual(pl.plan_pages(1850, 1000, 5000, "A4", False)[1], 2)
        self.assertEqual(pl.plan_pages(1851, 1000, 5000, "A4", False)[1], 3)
        self.assertEqual(pl.plan_pages(900, 2700, 5000, "A4", False), (2, 1))
        self.assertEqual(pl.plan_pages(3000, 3000, 5000, "A4", True), (4, 3))  # 950 m tall: 1 + ceil(2050 / 900)

    def test_orientation_and_scale_change_the_count(self):
        portrait = pl.plan_pages(2000, 1000, 5000, "A4", False)
        landscape = pl.plan_pages(2000, 1000, 5000, "A4", True)
        self.assertGreater(portrait[1], landscape[1])
        self.assertEqual(pl.plan_pages(1900, 1000, 10000, "A4", False), (1, 1))
        self.assertGreater(
            pl.plan_pages(2000, 1000, 2500, "A4", False)[1], pl.plan_pages(2000, 1000, 5000, "A4", False)[1]
        )

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            pl.plan_pages(0, 100, 5000)
        with self.assertRaises(ValueError):
            pl.plan_pages(100, 100, 5000, overlap=500)

    def test_page_rectangles_cover_the_area_with_overlap(self):
        extent = (0.0, 0.0, 1850.0, 1000.0)
        pages = pl.page_extents(extent, 5000, "A4", False)
        self.assertEqual([(r, c) for r, c, _ in pages], [(1, 1), (1, 2)])
        first, second = pages[0][2], pages[1][2]
        self.assertAlmostEqual(first[2] - first[0], 950.0)  # ground width of one page
        self.assertAlmostEqual(first[2] - second[0], 50.0)  # shared strip
        self.assertGreaterEqual(second[2], 1850.0)
        # Rows run from the top: the first row has the larger y.
        rows = pl.page_extents((0, 0, 900, 2700), 5000, "A4", False)
        self.assertGreater(rows[0][2][3], rows[1][2][3])

    def test_first_page_sits_on_the_top_left_of_the_area(self):
        extent = (100.0, 200.0, 2100.0, 1500.0)
        pages = pl.page_extents(extent, 5000, "A4", False)
        first = pages[0][2]
        self.assertAlmostEqual(first[0], 100.0)  # xmin
        self.assertAlmostEqual(first[3], 1500.0)  # ymax
        self.assertAlmostEqual(first[2] - first[0], 950.0)  # the scale is kept
        # The surplus goes past the right and bottom edges, onto the last pages.
        last = pages[-1][2]
        self.assertGreaterEqual(last[2], 2100.0)
        self.assertLessEqual(last[1], 200.0)
        for _, _, rect in pages:
            self.assertAlmostEqual(rect[2] - rect[0], 950.0)
            self.assertAlmostEqual(rect[3] - rect[1], 1385.0)

    def test_a_single_page_is_top_left_too(self):
        (_, _, rect), = pl.page_extents((10.0, 20.0, 110.0, 70.0), 5000, "A4", False)
        self.assertAlmostEqual(rect[0], 10.0)
        self.assertAlmostEqual(rect[3], 70.0)

    def test_label_text_and_confirmation(self):
        self.assertEqual(pl.page_label(1, 4, 1, 1), "1/4 (R1-C1)")
        self.assertEqual(pl.plan_text(1, 2), "予定: 2 枚（縦 1 × 横 2）")
        self.assertFalse(pl.needs_confirmation(4, 5))
        self.assertTrue(pl.needs_confirmation(3, 7))


def _start_qgis(cls):
    # One QgsApplication per process; layouts need one to exist.
    cls.qgs = QgsApplication.instance()
    if cls.qgs is None:
        cls.qgs = QgsApplication([], True)
        cls.qgs.initQgis()


class CreateLayoutTest(unittest.TestCase):
    setUpClass = classmethod(_start_qgis)

    def test_layout_has_one_page_and_map_per_tile_at_the_exact_scale(self):
        from qgis.core import QgsLayoutItemMap, QgsLayoutItemPage

        project = QgsProject()
        crs = QgsCoordinateReferenceSystem("EPSG:6676")
        layout = pl.create_print_layout(project, (0.0, 0.0, 1850.0, 1000.0), crs, "A4", False, 5000)
        self.assertIs(project.layoutManager().layoutByName(layout.name()), layout)
        self.assertEqual(layout.pageCollection().pageCount(), 2)
        for index in range(2):
            size = layout.pageCollection().page(index).pageSize()
            self.assertEqual((size.width(), size.height()), (210.0, 297.0))
        maps = [i for i in layout.items() if isinstance(i, QgsLayoutItemMap)]
        self.assertEqual(len(maps), 2)
        for item in maps:
            self.assertAlmostEqual(item.scale(), 5000.0, places=3)
            self.assertEqual(item.crs().authid(), "EPSG:6676")
        # A second layout with the same settings gets another name.
        again = pl.create_print_layout(project, (0.0, 0.0, 100.0, 100.0), crs, "A4", False, 5000)
        self.assertNotEqual(again.name(), layout.name())
        self.assertEqual(again.pageCollection().pageCount(), 1)

    def test_b4_landscape_page_size(self):
        project = QgsProject()
        crs = QgsCoordinateReferenceSystem("EPSG:6676")
        layout = pl.create_print_layout(project, (0.0, 0.0, 500.0, 500.0), crs, "B4", True, 2500)
        size = layout.pageCollection().page(0).pageSize()
        self.assertEqual((size.width(), size.height()), (364.0, 257.0))

    def test_geographic_crs_is_refused(self):
        with self.assertRaises(ValueError):
            pl.create_print_layout(QgsProject(), (0, 0, 1, 1), QgsCoordinateReferenceSystem("EPSG:4326"))


class ExportTabSectionTest(unittest.TestCase):
    setUpClass = classmethod(_start_qgis)
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def _dock_with_dem(self):
        main_dock, dock = self._dock()
        dock.dem_combo.setLayer(self.dem)
        return main_dock, dock

    def test_defaults_and_expected_count(self):
        _, dock = self._dock_with_dem()
        self.assertEqual(dock.pr_paper.currentText(), "A4")
        self.assertFalse(dock.pr_orientation.currentData())
        self.assertEqual(dock._print_scale(), 5000)
        # The DEM is 1000 x 1000 m: two columns on A4 portrait at 1:5,000.
        self.assertEqual(dock.pr_count_label.text(), "予定: 2 枚（縦 1 × 横 2）")

    def test_label_follows_every_input(self):
        _, dock = self._dock_with_dem()
        dock.pr_orientation.setCurrentIndex(1)  # landscape: 277 x 190 mm = 1385 x 950 m
        self.assertEqual(dock.pr_count_label.text(), "予定: 2 枚（縦 2 × 横 1）")
        dock.pr_scale.setCurrentIndex(0)  # 1:2,500
        self.assertEqual(dock._print_scale(), 2500)
        self.assertIn("枚", dock.pr_count_label.text())
        before = dock.pr_count_label.text()
        dock.pr_paper.setCurrentText("A3")
        self.assertNotEqual(dock.pr_count_label.text(), before)
        dock.pr_scale.setCurrentText("1:10,000")  # typed by hand
        self.assertEqual(dock._print_scale(), 10000)
        self.assertEqual(dock.pr_count_label.text(), "予定: 1 枚（縦 1 × 横 1）")
        # The target range wins over the whole DEM.
        dock.pr_paper.setCurrentText("A4")
        dock.pr_scale.setCurrentText("1:2500")
        whole = dock.pr_count_label.text()
        dock.ex_range.set_extent((QgsRectangle(-43800, 27700, -43700, 27800), "EPSG:6676"))
        self.assertEqual(dock.pr_count_label.text(), "予定: 1 枚（縦 1 × 横 1）")
        self.assertNotEqual(whole, dock.pr_count_label.text())
        dock.pr_scale.setCurrentText("abc")
        dock.ex_format.setCurrentIndex(2)
        self.assertFalse(dock.ex_run_btn.isEnabled())

    def test_button_creates_and_opens_the_layout_and_confirms_many_pages(self):
        from geol_route_mapper.ui import tab_export

        _, dock = self._dock_with_dem()
        dock.ex_format.setCurrentIndex(2)
        with patch.object(tab_export, "notify_user") as notify:
            dock._on_create_print_layout()  # nothing ticked: refused
        dock.iface.openLayoutDesigner.assert_not_called()
        self.assertIn("選ばれていません", notify.call_args[0][2])
        dock._tick_export_layers(lambda item: item.data(tab_export.ROLE_KIND) == "raster")
        with patch.object(tab_export, "notify_user"):
            dock._on_create_print_layout()
        dock.iface.openLayoutDesigner.assert_called_once()
        layout = dock.iface.openLayoutDesigner.call_args[0][0]
        self.assertEqual(layout.pageCollection().pageCount(), 2)

        # More than 20 pages: ask first, and do nothing on "No".
        dock.pr_scale.setCurrentText("1:100")
        dock.iface.openLayoutDesigner.reset_mock()
        with patch.object(tab_export.QMessageBox, "question", return_value=tab_export.QMessageBox.No) as ask, \
                patch.object(tab_export, "notify_user"):
            dock._on_create_print_layout()
        ask.assert_called_once()
        dock.iface.openLayoutDesigner.assert_not_called()


if __name__ == "__main__":
    unittest.main()
