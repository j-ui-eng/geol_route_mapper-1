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
        # A4 portrait, 1:5,000: the map frame is 178 x 265 mm = 890 x 1325 m.
        self.assertEqual(pl.plan_pages(850, 1300, 5000, "A4", False), (1, 1))
        self.assertEqual(pl.plan_pages(890, 1325, 5000, "A4", False), (1, 1))

    def test_grid_with_overlap(self):
        # 1000 m wide needs a second column; 5 % of 890 m (44.5 m) is shared.
        self.assertEqual(pl.plan_pages(1000, 1000, 5000, "A4", False), (1, 2))
        # step = 890 - 44.5 = 845.5 m: 2 columns cover up to 1735.5 m, 3 beyond.
        self.assertEqual(pl.plan_pages(1735, 1000, 5000, "A4", False)[1], 2)
        self.assertEqual(pl.plan_pages(1736, 1000, 5000, "A4", False)[1], 3)
        # rows: tile 1325 m, step 1258.75 m: 2 rows cover up to 2583.75 m.
        self.assertEqual(pl.plan_pages(850, 2500, 5000, "A4", False), (2, 1))
        self.assertEqual(pl.plan_pages(3000, 3000, 5000, "A4", True), (4, 3))  # 890 m tall: 1 + ceil(2110 / 845.5)

    def test_orientation_and_scale_change_the_count(self):
        portrait = pl.plan_pages(2000, 1000, 5000, "A4", False)
        landscape = pl.plan_pages(2000, 1000, 5000, "A4", True)
        self.assertGreater(portrait[1], landscape[1])
        self.assertEqual(pl.plan_pages(1700, 1000, 10000, "A4", False), (1, 1))
        self.assertGreater(
            pl.plan_pages(2000, 1000, 2500, "A4", False)[1], pl.plan_pages(2000, 1000, 5000, "A4", False)[1]
        )

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            pl.plan_pages(0, 100, 5000)

    def test_overlap_is_a_share_of_the_frame_for_every_paper_and_orientation(self):
        self.assertAlmostEqual(pl.OVERLAP_RATIO, 0.05)
        for paper in pl.PAPERS:
            for landscape in (False, True):
                tile_w, tile_h, step_w, step_h = pl.tile_steps_m(5000, paper, landscape)
                self.assertAlmostEqual((tile_w - step_w) / tile_w, 0.05)
                self.assertAlmostEqual((tile_h - step_h) / tile_h, 0.05)
        first, second = [p[2] for p in pl.page_extents((0, 0, 1700, 800), 5000, "B4", True)][:2]
        self.assertAlmostEqual((first[2] - second[0]) / (first[2] - first[0]), 0.05)

    def test_overlap_ratio_changes_the_count_and_is_range_checked(self):
        none = pl.plan_pages(1700, 1000, 5000, "A4", False, overlap_ratio=0.0)
        wide = pl.plan_pages(1700, 1000, 5000, "A4", False, overlap_ratio=0.25)
        self.assertEqual((none[1], wide[1]), (2, 3))  # step 890 m, or 667.5 m with 25 % overlap  
        for bad in (-0.01, 0.26, "x", None):
            with self.assertRaises(ValueError):
                pl.plan_pages(1000, 1000, 5000, overlap_ratio=bad)
        self.assertEqual(pl.check_overlap_ratio(0.25), 0.25)

    def test_page_rectangles_cover_the_area_with_overlap(self):
        extent = (0.0, 0.0, 1700.0, 1000.0)
        pages = pl.page_extents(extent, 5000, "A4", False)
        self.assertEqual([(r, c) for r, c, _ in pages], [(1, 1), (1, 2)])
        first, second = pages[0][2], pages[1][2]
        self.assertAlmostEqual(first[2] - first[0], 890.0)  # ground width of one page
        self.assertAlmostEqual(first[2] - second[0], 44.5)  # shared strip
        self.assertGreaterEqual(second[2], 1700.0)
        # Rows run from the top: the first row has the larger y.
        rows = pl.page_extents((0, 0, 850, 2500), 5000, "A4", False)
        self.assertGreater(rows[0][2][3], rows[1][2][3])

    def test_first_page_sits_on_the_top_left_of_the_area(self):
        extent = (100.0, 200.0, 2100.0, 1500.0)
        pages = pl.page_extents(extent, 5000, "A4", False)
        first = pages[0][2]
        self.assertAlmostEqual(first[0], 100.0)  # xmin
        self.assertAlmostEqual(first[3], 1500.0)  # ymax
        self.assertAlmostEqual(first[2] - first[0], 890.0)  # the scale is kept
        # The surplus goes past the right and bottom edges, onto the last pages.
        last = pages[-1][2]
        self.assertGreaterEqual(last[2], 2100.0)
        self.assertLessEqual(last[1], 200.0)
        for _, _, rect in pages:
            self.assertAlmostEqual(rect[2] - rect[0], 890.0)
            self.assertAlmostEqual(rect[3] - rect[1], 1325.0)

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
        layout = pl.create_print_layout(project, (0.0, 0.0, 1700.0, 1000.0), crs, "A4", False, 5000)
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


class GraticuleIntervalTest(unittest.TestCase):
    def _lon_span(self, scale, lat=36.25):
        import math

        ground = 0.178 * scale  # A4 portrait map frame width in metres
        return ground / (111320.0 * math.cos(math.radians(lat)))

    def test_round_steps_give_three_to_five_ticks_at_common_scales(self):
        from geol_route_mapper.core import graticule as g

        steps = set(g.GRATICULE_STEPS_DEG)
        for scale in (2500, 5000, 10000):
            span = self._lon_span(scale)
            step = g.choose_graticule_interval(span)
            self.assertIn(step, steps)
            self.assertTrue(3 <= int(span / step) <= 5, (scale, span / step))

    def test_expected_steps(self):
        from geol_route_mapper.core import graticule as g

        arc_s = 1.0 / 3600.0
        self.assertAlmostEqual(g.choose_graticule_interval(self._lon_span(5000)), 10 * arc_s)
        self.assertAlmostEqual(g.choose_graticule_interval(self._lon_span(2500)), 5 * arc_s)
        self.assertAlmostEqual(g.choose_graticule_interval(self._lon_span(10000)), 15 * arc_s)
        self.assertAlmostEqual(g.choose_graticule_interval(4.2), 1.0)  # wide areas: whole degrees
        self.assertEqual(g.choose_graticule_interval(0.0001), 1.0 / 3600.0)  # never below 1"

    def test_zero_span_is_refused(self):
        from geol_route_mapper.core import graticule as g

        with self.assertRaises(ValueError):
            g.choose_graticule_interval(0)


class NorthMarkTest(unittest.TestCase):
    def test_west_declination_tilts_magnetic_north_left(self):
        from geol_route_mapper.core import north_mark as nm

        true_deg, magnetic_deg = nm.mark_angles(7.5)
        self.assertEqual(true_deg, 0.0)
        self.assertEqual(magnetic_deg, -7.5)  # anticlockwise = left of true north
        true_deg, magnetic_deg = nm.mark_angles(-3.0)
        self.assertEqual(magnetic_deg, 3.0)  # east: right of true north

    def test_signs_match_azimuth_correction(self):
        from geol_route_mapper.core import north_mark as nm
        from geol_route_mapper.core.azimuth import azimuth_correction, grid_convergence

        crs = QgsCoordinateReferenceSystem("EPSG:32654")
        x, y = 400000.0, 4012000.0
        convergence = grid_convergence(x, y, crs)
        for west in (7.5, -3.0, 0.0):
            true_deg, magnetic_deg = nm.mark_angles(west, convergence)
            self.assertAlmostEqual(true_deg, convergence)
            # the grid azimuth of magnetic north is what azimuth_correction adds to 0
            self.assertAlmostEqual(magnetic_deg, azimuth_correction(west, x, y, crs))

    def test_convergence_rotates_both_arrows(self):
        from geol_route_mapper.core import north_mark as nm

        self.assertEqual(nm.mark_angles(7.5, 1.2), (1.2, 1.2 - 7.5))
        self.assertIn('rotate(1.20 ', nm.north_mark_svg(0.0, 1.2))

    def test_declination_text(self):
        from geol_route_mapper.core import north_mark as nm

        self.assertEqual(nm.format_declination(7.5), "W 7.5°")
        self.assertEqual(nm.format_declination(-3.0), "E 3.0°")
        self.assertEqual(nm.format_declination(0.0), "0°")
        self.assertEqual(nm.declination_phrase(7.5), "西 7.5°")
        self.assertEqual(nm.declination_phrase(-3.0), "東 3.0°")

    def test_svg_content(self):
        from geol_route_mapper.core import north_mark as nm
        import xml.dom.minidom

        west = nm.north_mark_svg(7.5)
        xml.dom.minidom.parseString(west)  # well-formed
        for text in (">TN<", ">MN<", "W 7.5°", 'rotate(-7.50 '):
            self.assertIn(text, west)
        zero = nm.north_mark_svg(0.0)
        self.assertIn(">N<", zero)
        self.assertNotIn("MN", zero)  # no magnetic arrow when there is no declination
        self.assertIn("0°", zero)
        east = nm.north_mark_svg(-3.0)
        self.assertIn("E 3.0°", east)
        self.assertIn('rotate(3.00 ', east)
        self.assertTrue(nm.svg_picture_path(west).startswith("base64:"))


class LayoutDecorationTest(unittest.TestCase):
    setUpClass = classmethod(_start_qgis)

    def _layout(self, **kw):
        self.project = QgsProject()  # the layout dies with its project
        crs = QgsCoordinateReferenceSystem("EPSG:32654")
        return pl.create_print_layout(self.project, (400000.0, 4010000.0, 401700.0, 4011000.0), crs, "A4", False, 5000, **kw)

    def test_each_map_has_an_outside_4326_graticule_without_inner_lines(self):
        from qgis.core import QgsLayoutItemMap, QgsLayoutItemMapGrid as Grid

        layout = self._layout()
        maps = [i for i in layout.items() if isinstance(i, QgsLayoutItemMap)]
        self.assertEqual(len(maps), 2)
        for item in maps:
            self.assertEqual(item.crs().authid(), "EPSG:32654")  # the map keeps the projected CRS
            self.assertAlmostEqual(item.scale(), 5000.0, places=3)
            (grid,) = item.grids().asList()
            self.assertEqual(grid.crs().authid(), "EPSG:4326")
            self.assertEqual(grid.style(), Grid.FrameAnnotationsOnly)  # no line inside the frame
            self.assertTrue(grid.annotationEnabled())
            for side in (Grid.Left, Grid.Right, Grid.Top, Grid.Bottom):
                self.assertEqual(grid.annotationPosition(side), Grid.OutsideMapFrame)
            self.assertEqual(grid.annotationFormat(), Grid.DegreeMinuteSecond)
            self.assertAlmostEqual(grid.intervalX(), 10.0 / 3600.0)
            self.assertAlmostEqual(grid.intervalY(), 10.0 / 3600.0)
        # one step for every page
        self.assertEqual(maps[0].grids().asList()[0].intervalX(), maps[1].grids().asList()[0].intervalX())

    def test_margin_leaves_room_for_the_labels_and_the_page_number(self):
        from qgis.core import QgsLayoutItemLabel, QgsLayoutItemMap

        layout = self._layout()
        self.assertGreaterEqual(pl.MARGIN_MM, 15.0)
        self.assertLessEqual(pl.MARGIN_MM, 18.0)
        item = min((i for i in layout.items() if isinstance(i, QgsLayoutItemMap)), key=lambda i: i.pos().y())
        self.assertAlmostEqual(item.rect().width(), 210.0 - 2 * pl.MARGIN_MM)
        label = min((i for i in layout.items() if isinstance(i, QgsLayoutItemLabel)), key=lambda i: i.pos().y())
        self.assertAlmostEqual(item.pos().y(), pl.MARGIN_MM)
        self.assertLess(label.pos().y() + label.rect().height(), pl.MARGIN_MM - 6.0)  # above the top labels

    def test_north_mark_and_scale_bar_sit_inside_the_frame_on_every_page(self):
        from qgis.core import QgsLayoutItemMap, QgsLayoutItemPicture, QgsLayoutItemScaleBar

        layout = self._layout(declination_west_deg=7.5)
        pictures = [i for i in layout.items() if isinstance(i, QgsLayoutItemPicture)]
        bars = [i for i in layout.items() if isinstance(i, QgsLayoutItemScaleBar)]
        maps = [i for i in layout.items() if isinstance(i, QgsLayoutItemMap)]
        self.assertEqual((len(pictures), len(bars)), (2, 2))
        for item in pictures + bars:
            inside = [m for m in maps if m.sceneBoundingRect().contains(item.sceneBoundingRect())]
            self.assertEqual(len(inside), 1)
            self.assertTrue(item.hasBackground())
        for picture in pictures:
            self.assertLessEqual(picture.rect().width(), 24.0)
            self.assertTrue(picture.picturePath().startswith("base64:"))

    def test_overlap_ratio_and_declination_reach_the_layout(self):
        none = self._layout(overlap_ratio=0.0)
        self.assertEqual(none.pageCollection().pageCount(), 2)  # 1700 m: 890 + 890
        with self.assertRaises(ValueError):
            self._layout(overlap_ratio=0.3)


class ExportTabSectionTest(unittest.TestCase):
    setUpClass = classmethod(_start_qgis)
    setUp = base.TestPersistenceAndPicking.setUp
    _dock = base.TestPersistenceAndPicking._dock

    def _dock_with_dem(self):
        main_dock, dock = self._dock()
        dock.dem_combo.setLayer(self.dem)
        return main_dock, dock

    def test_declination_note_follows_tab_2(self):
        _, dock = self._dock_with_dem()
        dock.st_declination.setValue(7.5)
        self.assertEqual(dock.pr_decl_label.text(), "磁北偏角: 西 7.5°（Tab 2 の設定）")
        dock.st_declination.setValue(-3.0)
        self.assertIn("東 3.0°", dock.pr_decl_label.text())
        dock.st_declination.setValue(0.0)
        self.assertIn("0°", dock.pr_decl_label.text())

    def test_defaults_and_expected_count(self):
        _, dock = self._dock_with_dem()
        self.assertEqual(dock.pr_paper.currentText(), "A4")
        self.assertFalse(dock.pr_orientation.currentData())
        self.assertEqual(dock._print_scale(), 5000)
        # The DEM is 1000 x 1000 m: two columns on A4 portrait at 1:5,000.
        self.assertEqual(dock.pr_count_label.text(), "予定: 2 枚（縦 1 × 横 2）")

    def test_label_follows_every_input(self):
        _, dock = self._dock_with_dem()
        dock.pr_orientation.setCurrentIndex(1)  # landscape: 265 x 178 mm = 1325 x 890 m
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
