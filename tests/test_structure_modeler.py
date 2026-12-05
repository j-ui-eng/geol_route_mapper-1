# -*- coding: utf-8 -*-
"""Unit tests for GeolRouteMapper structure_modeler (Rule of Vs & sub-pixel accuracy)."""

import math
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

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

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from processing.core.Processing import Processing  # noqa: E402

from geol_route_mapper.core.exporter import (  # noqa: E402
    export_layers_to_vector,
    export_to_mbtiles,
)
from geol_route_mapper.core.interpolation import fit_hermite_rbf  # noqa: E402
from geol_route_mapper.core.structure_modeler import (  # noqa: E402
    create_curved_stratum_raster,
    create_dip_constrained_stratum_raster,
    create_hermite_rbf_stratum_raster,
    create_planar_stratum_raster,
    extract_cross_section_profile,
    extract_stratum_contours_and_boundary,
    load_trial_json,
    save_trial_json,
    strike_dip_to_normal,
)
from geol_route_mapper.core.utils import ensure_projected_dem  # noqa: E402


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
        # One QgsApplication per process: re-initialising after exitQgis() crashes.
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()
        Processing.initialize()
        cls.tmp_dir = tempfile.mkdtemp(prefix="geol_test_")
        cls.dem_path = os.path.join(cls.tmp_dir, "v_valley_dem.tif")
        cls.cell_size = _create_v_valley_dem(cls.dem_path)

    @classmethod
    def tearDownClass(cls):
        # The shared QgsApplication is left alive; the process exit releases it.
        pass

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

    def test_consecutive_geographic_dem_reprojection_no_lock(self):
        """Two geographic DEMs reprojected consecutively produce unique files without lock."""
        def _write_geo_dem(path):
            driver = gdal.GetDriverByName("GTiff")
            ds = driver.Create(path, 20, 20, 1, gdal.GDT_Float32)
            ds.SetGeoTransform((139.0, 0.001, 0.0, 35.5, 0.0, -0.001))
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(4326)
            ds.SetProjection(srs.ExportToWkt())
            ds.GetRasterBand(1).WriteArray(np.full((20, 20), 100.0, dtype=np.float32))
            ds.FlushCache()
            ds = None

        geo1 = os.path.join(self.tmp_dir, "geo_one.tif")
        geo2 = os.path.join(self.tmp_dir, "geo_two.tif")
        _write_geo_dem(geo1)
        _write_geo_dem(geo2)

        layer1 = QgsRasterLayer(geo1, "geo_one")
        layer2 = QgsRasterLayer(geo2, "geo_two")
        out_dir = os.path.join(self.tmp_dir, "utm_shared")

        proj1 = ensure_projected_dem(layer1, output_dir=out_dir)
        proj2 = ensure_projected_dem(layer2, output_dir=out_dir)

        self.assertTrue(proj1.isValid())
        self.assertTrue(proj2.isValid())
        self.assertFalse(proj1.crs().isGeographic())
        self.assertFalse(proj2.crs().isGeographic())
        self.assertNotEqual(proj1.source(), proj2.source())

    def test_dip_constrained_and_cross_section_profile(self):
        """Dip-constrained model and cross-section profile match z_terrain==z_stratum at DeltaZ=0."""
        attitudes = [
            (300.0, 500.0, 220.0, 90.0, 25.0),
            (700.0, 500.0, 220.0, 90.0, 25.0),
            (500.0, 300.0, 140.0, 90.0, 35.0),
        ]
        stratum_path = os.path.join(self.tmp_dir, "stratum_dip_constrained.tif")
        create_dip_constrained_stratum_raster(
            self.dem_path, stratum_path, outcrop_attitudes=attitudes
        )

        profile = extract_cross_section_profile(
            self.dem_path,
            stratum_path,
            start_xy=(500.0, 100.0),
            end_xy=(500.0, 900.0),
            num_samples=81,
        )
        self.assertEqual(len(profile["distances"]), 81)
        self.assertGreater(len(profile["zero_crossings"]), 0)
        for zc in profile["zero_crossings"]:
            self.assertAlmostEqual(zc["z_terrain"], zc["z_stratum"], places=5)

    def test_export_vector_with_style_and_mbtiles(self):
        """GeoJSON, FlatGeobuf (with style attributes), and MBTiles export succeed."""
        stratum_path = os.path.join(self.tmp_dir, "stratum_export.tif")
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
            contour_interval=20.0,
            model_name="export_test",
        )
        bd_layer = res["boundary_layer"]

        gj_dir = os.path.join(self.tmp_dir, "out_geojson")
        fgb_dir = os.path.join(self.tmp_dir, "out_fgb")
        gj_paths = export_layers_to_vector(
            [bd_layer], gj_dir, driver_name="GeoJSON", stratum_name="export_test"
        )
        fgb_paths = export_layers_to_vector(
            [bd_layer], fgb_dir, driver_name="FlatGeobuf", stratum_name="export_test"
        )
        self.assertEqual(len(gj_paths), 1)
        self.assertEqual(len(fgb_paths), 1)
        self.assertTrue(os.path.exists(gj_paths[0]))
        self.assertTrue(os.path.exists(fgb_paths[0]))

        reloaded = QgsVectorLayer(fgb_paths[0], "reloaded_fgb", "ogr")
        self.assertTrue(reloaded.isValid())
        self.assertEqual(reloaded.crs().authid(), "EPSG:4326")
        field_names = {f.name() for f in reloaded.fields()}
        self.assertTrue({"stroke_color", "stroke_width", "stratum_name"}.issubset(field_names))
        feat = next(reloaded.getFeatures())
        self.assertEqual(feat["stratum_name"], "export_test")

        mbtiles_path = os.path.join(self.tmp_dir, "test_out.mbtiles")
        with patch("geol_route_mapper.core.exporter.processing.run") as mock_run:
            mock_run.return_value = {"OUTPUT_FILE": mbtiles_path}
            out_mb = export_to_mbtiles(
                mbtiles_path,
                extent=QgsRectangle(0.0, 0.0, 1000.0, 1000.0),
                crs=QgsCoordinateReferenceSystem("EPSG:32654"),
                min_zoom=12,
                max_zoom=15,
            )
            mock_run.assert_called_once()
            alg_id, params = mock_run.call_args[0]
            self.assertIn(alg_id, ("native:tilesxyzmbtiles", "qgis:tilesxyzmbtiles"))
            self.assertEqual(params["ZOOM_MIN"], 12)
            self.assertEqual(params["ZOOM_MAX"], 15)
            self.assertEqual(params["OUTPUT_FILE"], mbtiles_path)
            self.assertEqual(out_mb, mbtiles_path)

    def test_trial_json_roundtrip_reproduces_boundary(self):
        """Saving and reloading trial_NN.json reproduces identical parameters and boundary."""
        trial_data = {
            "model_name": "roundtrip_test",
            "mode": "planar",
            "contour_interval": 10.0,
            "params": {
                "x0": 500.0,
                "y0": 500.0,
                "z0": 200.0,
                "strike_deg": 90.0,
                "dip_deg": 30.0,
            },
        }
        trials_dir = os.path.join(self.tmp_dir, "geol_trials")
        json_path = save_trial_json(trial_data, trials_dir=trials_dir, trial_index=1)
        self.assertTrue(os.path.basename(json_path) == "trial_01.json")

        loaded = load_trial_json(json_path)
        self.assertEqual(loaded["model_name"], trial_data["model_name"])
        self.assertEqual(loaded["mode"], trial_data["mode"])
        self.assertEqual(loaded["params"], trial_data["params"])

        p1 = trial_data["params"]
        p2 = loaded["params"]
        s1 = os.path.join(self.tmp_dir, "s1.tif")
        s2 = os.path.join(self.tmp_dir, "s2.tif")
        create_planar_stratum_raster(self.dem_path, s1, **p1)
        create_planar_stratum_raster(self.dem_path, s2, **p2)
        r1 = extract_stratum_contours_and_boundary(self.dem_path, s1, output_dir=os.path.join(self.tmp_dir, "r1"), model_name="m1")
        r2 = extract_stratum_contours_and_boundary(self.dem_path, s2, output_dir=os.path.join(self.tmp_dir, "r2"), model_name="m2")
        self.assertEqual(r1["boundary_layer"].featureCount(), r2["boundary_layer"].featureCount())
        wkt1 = [f.geometry().asWkt() for f in r1["boundary_layer"].getFeatures()]
        wkt2 = [f.geometry().asWkt() for f in r2["boundary_layer"].getFeatures()]
        self.assertEqual(wkt1, wkt2)

    def test_nan_nodata_and_all_nodata_dem(self):
        """DEMs with NaN NoData write -9999.0, and all-NoData DEMs raise ValueError."""
        nan_dem = os.path.join(self.tmp_dir, "nan_dem.tif")
        _create_v_valley_dem(nan_dem, rows=10, cols=10)
        ds = gdal.Open(nan_dem, gdal.GA_Update)
        band = ds.GetRasterBand(1)
        arr = band.ReadAsArray().astype(np.float32)
        arr[0, 0] = np.nan
        band.SetNoDataValue(float("nan"))
        band.WriteArray(arr)
        ds = None

        out_tif = os.path.join(self.tmp_dir, "nan_out.tif")
        create_planar_stratum_raster(nan_dem, out_tif, 50.0, 50.0, 100.0, 90.0, 20.0)
        out_ds = gdal.Open(out_tif, gdal.GA_ReadOnly)
        out_band = out_ds.GetRasterBand(1)
        self.assertEqual(out_band.GetNoDataValue(), -9999.0)
        self.assertEqual(out_band.ReadAsArray()[0, 0], -9999.0)
        out_ds = None

        all_nan_dem = os.path.join(self.tmp_dir, "all_nan_dem.tif")
        _create_v_valley_dem(all_nan_dem, rows=5, cols=5)
        ds = gdal.Open(all_nan_dem, gdal.GA_Update)
        band = ds.GetRasterBand(1)
        band.SetNoDataValue(float("nan"))
        band.WriteArray(np.full((5, 5), np.nan, dtype=np.float32))
        ds = None
        with self.assertRaises(ValueError):
            create_dip_constrained_stratum_raster(
                all_nan_dem,
                os.path.join(self.tmp_dir, "all_nan_out.tif"),
                [(50.0, 50.0, 100.0, 90.0, 20.0)],
            )

    def test_trial_json_v2_roundtrip_and_v1_backward_compatibility(self):
        """v2 JSON saves/reloads extended fields, and v1 JSON gets defaults."""
        import json

        trials_dir = os.path.join(self.tmp_dir, "geol_trials_v2")
        v2_data = {
            "model_name": "FmA_Base",
            "mode": "dip_constrained",
            "magnetic_declination_deg": 7.5,
            "dip_only_weight": 0.7,
            "outcrops": [
                {
                    "id": "OC_01",
                    "role": "boundary",
                    "x": 382450.2,
                    "y": 4012300.5,
                    "z": 1240.0,
                    "strike_rhr": 30.0,
                    "dip": 45.0,
                    "unit_label": "Fm_A",
                    "raw_lithology": "中粒砂岩",
                },
                {
                    "id": "OC_02",
                    "role": "dip_only",
                    "x": 382610.0,
                    "y": 4012410.0,
                    "z": 1295.0,
                    "strike_rhr": 38.0,
                    "dip": 52.0,
                    "unit_label": "Fm_A",
                    "raw_lithology": "細粒砂岩",
                },
            ],
            "params": {"points": [[382450.2, 4012300.5, 1240.0, 30.0, 45.0]]},
        }
        v2_path = save_trial_json(v2_data, trials_dir=trials_dir, trial_index=3)
        loaded_v2 = load_trial_json(v2_path)
        self.assertEqual(loaded_v2["schema_version"], 2)
        self.assertEqual(loaded_v2["trial_id"], "trial_03")
        self.assertEqual(loaded_v2["magnetic_declination_deg"], 7.5)
        self.assertEqual(loaded_v2["declination_west_deg"], 7.5)
        self.assertEqual(loaded_v2["dip_only_weight"], 0.7)
        self.assertEqual(len(loaded_v2["outcrops"]), 2)
        self.assertEqual(loaded_v2["outcrops"][1]["role"], "dip_only")
        self.assertEqual(loaded_v2["outcrops"][0]["raw_lithology"], "中粒砂岩")

        # v1 JSON without schema_version or v2 keys, plus partial outcrop entry
        v1_path = os.path.join(trials_dir, "trial_01.json")
        v1_payload = {
            "model_name": "LegacyModel",
            "mode": "planar",
            "declination_west_deg": 6.2,
            "outcrops": [{"id": "OC_OLD", "x": 100.0, "y": 200.0, "z": 50.0}],
            "params": {"x0": 100.0, "y0": 200.0, "z0": 50.0, "strike_deg": 90.0, "dip_deg": 30.0},
        }
        with open(v1_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(v1_payload, f)

        loaded_v1 = load_trial_json(v1_path)
        self.assertEqual(loaded_v1["schema_version"], 1)
        self.assertEqual(loaded_v1["magnetic_declination_deg"], 6.2)
        self.assertEqual(loaded_v1["dip_only_weight"], 0.5)
        self.assertEqual(loaded_v1["outcrops"][0]["role"], "boundary")
        self.assertEqual(loaded_v1["outcrops"][0]["unit_label"], "")
        self.assertEqual(loaded_v1["outcrops"][0]["raw_lithology"], "")

    def test_boundary_and_dip_only_separation_and_vertical_guard(self):
        """dip_only constraints affect planar, dip_constrained, and hermite_rbf; vertical dip raises."""
        # 1) Planar weighted average normal
        p_single = os.path.join(self.tmp_dir, "planar_single.tif")
        p_avg = os.path.join(self.tmp_dir, "planar_avg.tif")
        create_planar_stratum_raster(self.dem_path, p_single, 500.0, 500.0, 200.0, 90.0, 20.0)
        create_planar_stratum_raster(
            self.dem_path,
            p_avg,
            500.0,
            500.0,
            200.0,
            90.0,
            20.0,
            dip_only_attitudes=[(550.0, 500.0, 90.0, 50.0)],
            dip_only_weight=0.5,
            use_average_normal=True,
        )
        ds1, ds2 = gdal.Open(p_single), gdal.Open(p_avg)
        a1, a2 = ds1.GetRasterBand(1).ReadAsArray(), ds2.GetRasterBand(1).ReadAsArray()
        ds1 = ds2 = None
        self.assertGreater(float(np.abs(a1 - a2).max()), 1.0)

        # 2) Dip-constrained with position-only boundary + dip_only constraint & max_distance
        dc_out = os.path.join(self.tmp_dir, "dc_sep.tif")
        create_dip_constrained_stratum_raster(
            self.dem_path,
            dc_out,
            outcrop_attitudes=[(300.0, 500.0, 200.0, None, None), (700.0, 500.0, 200.0, None, None)],
            dip_only_attitudes=[(500.0, 600.0, 90.0, 35.0), (500.0, 950.0, 90.0, 75.0)],
            dip_only_weight=0.5,
            dip_only_max_distance=300.0,
        )
        ds_dc = gdal.Open(dc_out)
        arr_dc = ds_dc.GetRasterBand(1).ReadAsArray()
        ds_dc = None
        self.assertTrue(np.isfinite(arr_dc).all())
        # Boundary points remain at ~200 m while south/north reflect dip=35 deg
        self.assertLess(float(arr_dc[80, 50]), float(arr_dc[20, 50]))

        # 3) Hermite RBF with dip_only constraint
        boundaries = [(200.0, 500.0, 200.0, 90.0, 20.0), (800.0, 500.0, 200.0, 90.0, 20.0)]
        f_no_dip = fit_hermite_rbf(boundaries, dip_only_attitudes=None)
        f_with_dip = fit_hermite_rbf(
            boundaries,
            dip_only_attitudes=[(500.0, 650.0, 90.0, 50.0)],
            dip_only_weight=0.8,
        )
        self.assertAlmostEqual(float(f_with_dip(200.0, 500.0)), 200.0, places=3)
        self.assertNotAlmostEqual(float(f_no_dip(500.0, 300.0)), float(f_with_dip(500.0, 300.0)), places=1)
        rbf_out = os.path.join(self.tmp_dir, "rbf_sep.tif")
        create_hermite_rbf_stratum_raster(
            self.dem_path,
            rbf_out,
            boundaries,
            dip_only_attitudes=[(500.0, 650.0, 90.0, 50.0)],
            dip_only_weight=0.5,
        )
        self.assertTrue(os.path.isfile(rbf_out))

        # 4) Vertical dip guard (>= 90 deg) applies to dip_only outcrops in all three models
        with self.assertRaises(ValueError):
            create_planar_stratum_raster(
                self.dem_path,
                p_avg,
                500.0,
                500.0,
                200.0,
                90.0,
                20.0,
                dip_only_attitudes=[(550.0, 500.0, 90.0, 90.0)],
                use_average_normal=True,
            )
        with self.assertRaises(ValueError):
            create_dip_constrained_stratum_raster(
                self.dem_path,
                dc_out,
                outcrop_attitudes=[(300.0, 500.0, 200.0, 90.0, 20.0)],
                dip_only_attitudes=[(500.0, 600.0, 90.0, 90.0)],
            )
        with self.assertRaises(ValueError):
            fit_hermite_rbf(boundaries, dip_only_attitudes=[(500.0, 650.0, 90.0, 90.0)])


if __name__ == "__main__":
    unittest.main()
