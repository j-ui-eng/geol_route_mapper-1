# -*- coding: utf-8 -*-
"""Unit tests for cross-section profile drawing and CSV export (T-023)."""

import csv
import os
import sys
import tempfile
import unittest
import warnings

import numpy as np
from osgeo import gdal, osr

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARENT_DIR = os.path.dirname(_PLUGIN_DIR)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PROCESSING_PATH = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PROCESSING_PATH) and _PROCESSING_PATH not in sys.path:
    sys.path.append(_PROCESSING_PATH)

from geol_route_mapper.core.profile_plot import (  # noqa: E402
    CSV_COLUMNS,
    _jp_font_families,
    draw_profile,
    write_profile_csv,
)
from geol_route_mapper.core.structure_modeler import extract_cross_section_profile  # noqa: E402

CELL = 10.0
SIZE = 40  # 400 m x 400 m


def _write_plane(path, func):
    ds = gdal.GetDriverByName("GTiff").Create(path, SIZE, SIZE, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((0.0, CELL, 0.0, SIZE * CELL, 0.0, -CELL))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    xs = (np.arange(SIZE) + 0.5) * CELL
    ys = SIZE * CELL - (np.arange(SIZE) + 0.5) * CELL
    xx, yy = np.meshgrid(xs, ys)
    ds.GetRasterBand(1).WriteArray(func(xx, yy).astype("float32"))
    ds = None


class ProfilePlotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gdal.AllRegister()
        cls.tmp = tempfile.mkdtemp(prefix="geol_profile_test_")
        cls.dem = os.path.join(cls.tmp, "dem.tif")
        cls.stratum = os.path.join(cls.tmp, "stratum.tif")
        _write_plane(cls.dem, lambda x, y: 100.0 + 0.1 * x)  # rises to the east
        _write_plane(cls.stratum, lambda x, y: 120.0 - 0.1 * x)  # falls to the east
        # Terrain meets the stratum where 100 + 0.1x = 120 - 0.1x, i.e. x = 100 m.
        cls.profile = extract_cross_section_profile(
            cls.dem, cls.stratum, (10.0, 200.0), (390.0, 200.0), num_samples=191
        )

    def test_profile_finds_the_boundary_crossing(self):
        crossings = self.profile["zero_crossings"]
        self.assertEqual(len(crossings), 1)
        self.assertAlmostEqual(crossings[0]["x"], 100.0, delta=1.0)

    def test_csv_has_header_rows_and_lf_endings(self):
        path = os.path.join(self.tmp, "profile.csv")
        rows = write_profile_csv(self.profile, path)
        self.assertEqual(rows, 191)
        with open(path, "rb") as f:
            raw = f.read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\n", raw)
        with open(path, encoding="utf-8", newline="") as f:
            table = list(csv.reader(f))
        self.assertEqual(tuple(table[0]), CSV_COLUMNS)
        self.assertEqual(len(table), 192)
        self.assertAlmostEqual(float(table[1][0]), 0.0, places=3)

    def test_csv_leaves_nan_cells_empty(self):
        profile = {name: np.array([0.0, 1.0]) for name in CSV_COLUMNS}
        profile["distances"] = profile.pop("distance")
        profile["z_stratum"] = np.array([np.nan, 5.0])
        path = os.path.join(self.tmp, "nan.csv")
        write_profile_csv(profile, path)
        with open(path, encoding="utf-8", newline="") as f:
            table = list(csv.reader(f))
        self.assertEqual(table[1][CSV_COLUMNS.index("z_stratum")], "")
        self.assertEqual(table[2][CSV_COLUMNS.index("z_stratum")], "5.0000")

    def test_draw_profile_adds_lines_markers_and_labels(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure

        fig = Figure()
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        draw_profile(ax, self.profile, title="テスト")
        with warnings.catch_warnings():
            # A "Glyph missing" warning means the Japanese labels would render as boxes.
            if _jp_font_families() != ["DejaVu Sans"]:
                warnings.simplefilter("error", UserWarning)
            fig.canvas.draw()
        labels = {line.get_label() for line in ax.get_lines()}
        self.assertTrue({"地表", "地層面", "境界（ΔZ=0）"} <= labels)
        self.assertEqual(ax.get_title(), "テスト")


if __name__ == "__main__":
    unittest.main()
