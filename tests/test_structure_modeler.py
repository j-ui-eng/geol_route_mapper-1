# -*- coding: utf-8 -*-
"""Unit tests for GeolRouteMapper structure_modeler (Rule of Vs & sub-pixel accuracy)."""

import math
import os
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, osr

# Ensure QGIS Processing plugin is importable in standalone test runs
_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARENT_DIR = os.path.dirname(_PLUGIN_DIR)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PROCESSING_PATH = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PROCESSING_PATH) and _PROCESSING_PATH not in sys.path:
    sys.path.append(_PROCESSING_PATH)

from qgis.core import QgsApplication  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402

from geol_route_mapper.core.structure_modeler import (  # noqa: E402
    create_curved_stratum_raster,
    create_planar_stratum_raster,
    extract_stratum_contours_and_boundary,
    strike_dip_to_normal,
)


def _create_v_valley_dem(dem_path, cols=101, rows=101, cell_size=10.0):
    """Create a synthetic V-shaped valley DEM (EPSG:32654, UTM Zone 54N).

    Valley axis runs N-S at x = 500 m, sloping southward (-Y) at gradient 0.25:
        z_terrain(x, y) = 200.0 + 0.25 * (y - 500.0) + 0.50 * |x - 500.0|
    """
    x_origin = 0.0
    y_origin = rows * cell_size  # 1010.0 so pixel centers span 5..1005

    col_idx = np.arange(cols, dtype=np.float64) + 0.5
    row_idx = np.arange(rows, dtype=np.float64) + 0.5
    cc, rr = np.meshgrid(col_idx, row_idx)

    x_grid = x_origin + cc * cell_size
    y_grid = y_origin - rr * cell_size

    z_terrain = 200.0 + 0.25 * (y_grid - 500.0) + 0.50 * np.abs(x_grid - 500.0)

    driver = gdal.GetDriverByName("GTiff")
    ds = driver.Create(dem_path, cols, rows, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x_origin, cell_size, 0.0, y_origin, 0.0, -cell_size))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(-9999.0)
    band.WriteArray(z_terrain.astype(np.float32))
    band.FlushCache()
    ds = None
    return cell_size


class TestStructureModeler(unittest.TestCase):
    """Verify planar and curved stratum modeling and DeltaZ=0 boundary extraction."""

    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication([], False)
        cls.qgs.initQgis()
        Processing.initialize()
        cls.tmp_dir = tempfile.mkdtemp(prefix="geol_test_")
        cls.dem_path = os.path.join(cls.tmp_dir, "v_valley_dem.tif")
        cls.cell_size = _create_v_valley_dem(cls.dem_path)

    @classmethod
    def tearDownClass(cls):
        cls.qgs.exitQgis()

    def test_strike_dip_validation(self):
        """RHR strike/dip validation rejects vertical (>=90) or out-of-range angles."""
        nx, ny, nz = strike_dip_to_normal(0.0, 0.0)
        self.assertAlmostEqual(nx, 0.0, places=6)
        self.assertAlmostEqual(ny, 0.0, places=6)
        self.assertAlmostEqual(nz, 1.0, places=6)

        with self.assertRaises(ValueError):
            strike_dip_to_normal(90.0, 90.0)
        with self.assertRaises(ValueError):
            strike_dip_to_normal(-10.0, 30.0)
        with self.assertRaises(ValueError):
            strike_dip_to_normal(370.0, 30.0)

    def _assert_boundary_matches_analytical(self, boundary_layer, y_exact_fn):
        """Assert extracted DeltaZ=0 vertices match analytical curve within < 1 pixel."""
        self.assertTrue(boundary_layer.isValid())
        self.assertGreater(boundary_layer.featureCount(), 0)

        max_err_m = 0.0
        vertex_count = 0
        for feat in boundary_layer.getFeatures():
            self.assertAlmostEqual(float(feat["DELTA_Z"]), 0.0, places=4)
            geom = feat.geometry()
            for pt in geom.vertices():
                y_exact = y_exact_fn(pt.x())
                # Vertical-in-Y distance; perpendicular distance is <= |y - y_exact|
                err_m = abs(pt.y() - y_exact)
                if err_m > max_err_m:
                    max_err_m = err_m
                vertex_count += 1

        self.assertGreater(vertex_count, 5)
        max_err_pixels = max_err_m / self.cell_size
        self.assertLess(
            max_err_pixels,
            1.0,
            f"Boundary error {max_err_pixels:.4f} px exceeds 1 pixel",
        )

    def test_rule_of_vs_downstream_dip_steeper_than_valley(self):
        """Strike=90 (dips South/downstream at 30 deg > valley 0.25): V points downstream."""
        stratum_path = os.path.join(self.tmp_dir, "stratum_downstream.tif")
        create_planar_stratum_raster(
            self.dem_path,
            stratum_path,
            x0=500.0,
            y0=500.0,
            z0=200.0,
            strike_deg=90.0,
            dip_deg=30.0,
        )
        res = extract_stratum_contours_and_boundary(
            self.dem_path,
            stratum_path,
            output_dir=self.tmp_dir,
            contour_interval=10.0,
            model_name="downstream_steep",
        )
        boundary = res["boundary_layer"]

        # Analytical DeltaZ = 0: y = 500 + 0.50 / (tan(30 deg) - 0.25) * |x - 500|
        denom = math.tan(math.radians(30.0)) - 0.25
        y_exact = lambda x: 500.0 + (0.50 / denom) * abs(x - 500.0)
        self._assert_boundary_matches_analytical(boundary, y_exact)

        # Verify Rule of Vs: valley floor vertex (near x=500) has smaller Y than wall vertices
        ys_center = []
        ys_wall = []
        for feat in boundary.getFeatures():
            for pt in feat.geometry().vertices():
                if abs(pt.x() - 500.0) < 20.0:
                    ys_center.append(pt.y())
                elif abs(pt.x() - 500.0) > 100.0:
                    ys_wall.append(pt.y())
        self.assertTrue(ys_center and ys_wall)
        self.assertLess(min(ys_center), min(ys_wall))

    def test_rule_of_vs_upstream_dip(self):
        """Strike=270 (dips North/upstream at 30 deg): V points upstream."""
        stratum_path = os.path.join(self.tmp_dir, "stratum_upstream.tif")
        create_planar_stratum_raster(
            self.dem_path,
            stratum_path,
            x0=500.0,
            y0=500.0,
            z0=200.0,
            strike_deg=270.0,
            dip_deg=30.0,
        )
        res = extract_stratum_contours_and_boundary(
            self.dem_path,
            stratum_path,
            output_dir=self.tmp_dir,
            contour_interval=10.0,
            model_name="upstream",
        )
        boundary = res["boundary_layer"]

        # Analytical DeltaZ = 0: y = 500 - 0.50 / (tan(30 deg) + 0.25) * |x - 500|
        denom = math.tan(math.radians(30.0)) + 0.25
        y_exact = lambda x: 500.0 - (0.50 / denom) * abs(x - 500.0)
        self._assert_boundary_matches_analytical(boundary, y_exact)

        # Verify Rule of Vs: valley floor vertex (near x=500) has larger Y than wall vertices
        ys_center = []
        ys_wall = []
        for feat in boundary.getFeatures():
            for pt in feat.geometry().vertices():
                if abs(pt.x() - 500.0) < 20.0:
                    ys_center.append(pt.y())
                elif abs(pt.x() - 500.0) > 100.0:
                    ys_wall.append(pt.y())
        self.assertTrue(ys_center and ys_wall)
        self.assertGreater(max(ys_center), max(ys_wall))

    def test_curved_rbf_model_and_boundary(self):
        """RBF curved model interpolates control points and extracts DeltaZ=0 boundary."""
        control_pts = [
            (200.0, 200.0, 150.0),
            (800.0, 200.0, 150.0),
            (500.0, 500.0, 200.0),
            (200.0, 800.0, 320.0),
            (800.0, 800.0, 320.0),
        ]
        stratum_path = os.path.join(self.tmp_dir, "stratum_curved.tif")
        create_curved_stratum_raster(
            self.dem_path, stratum_path, control_points=control_pts
        )
        res = extract_stratum_contours_and_boundary(
            self.dem_path,
            stratum_path,
            output_dir=self.tmp_dir,
            contour_interval=20.0,
            model_name="curved",
        )
        self.assertTrue(res["stratum_contours_layer"].isValid())
        self.assertTrue(res["boundary_layer"].isValid())
        self.assertGreater(res["boundary_layer"].featureCount(), 0)


if __name__ == "__main__":
    unittest.main()
