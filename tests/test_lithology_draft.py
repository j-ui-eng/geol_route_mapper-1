# -*- coding: utf-8 -*-
"""Tests for Tab 3-A priority stack persistence and lithology draft generation."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock

import numpy as np
from osgeo import gdal, osr

import test_structure_modeler  # noqa: F401  (starts QGIS)
from qgis.PyQt import sip

from geol_route_mapper.core.lithology_draft import (
    SIDE_ABOVE,
    SIDE_BELOW,
    generate_lithology_draft,
    load_lithology_stack,
    save_lithology_stack,
)
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget


def _write_raster(path, array):
    ds = gdal.GetDriverByName("GTiff").Create(
        path, array.shape[1], array.shape[0], 1, gdal.GDT_Float32
    )
    ds.SetGeoTransform((0.0, 10.0, 0.0, array.shape[0] * 10.0, 0.0, -10.0))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6676)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(array.astype(np.float32))
    ds = None


class LithologyDraftTest(unittest.TestCase):
    def test_stack_json_round_trip(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "lithology_stack.json")
            payload = {
                "base_unit": {"unit_name": "Base", "fill_color": "#CCCCCC"},
                "stack": [
                    {
                        "priority": 1,
                        "trial_name": "Trial_01_A",
                        "side": SIDE_BELOW,
                        "unit_name": "Granite",
                        "fill_color": "#F28B82",
                    }
                ],
                "min_polygon_area_m2": 50.0,
                "smooth": True,
            }
            save_lithology_stack(path, payload)
            loaded = load_lithology_stack(path)
            self.assertEqual(loaded["base_unit"]["unit_name"], "Base")
            self.assertEqual(loaded["stack"][0]["unit_name"], "Granite")
            self.assertEqual(loaded["stack"][0]["side"], SIDE_BELOW)
            self.assertEqual(loaded["min_polygon_area_m2"], 50.0)
            self.assertTrue(loaded["smooth"])

    def test_priority_stack_polygons_boundaries_and_extrapolation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dem = np.full((10, 10), 100.0)
            # Trial 1 (newest, priority 1): below (dem < s1) -> left 4 cols (x < 40)
            s1 = np.full((10, 10), 50.0)
            s1[:, :4] = 150.0
            # Trial 2 (older, priority 2): above (dem >= s2) -> left 7 cols (x < 70)
            s2 = np.full((10, 10), 150.0)
            s2[:, :7] = 50.0

            dem_p = os.path.join(tmp, "dem.tif")
            s1_p = os.path.join(tmp, "s1.tif")
            s2_p = os.path.join(tmp, "s2.tif")
            _write_raster(dem_p, dem)
            _write_raster(s1_p, s1)
            _write_raster(s2_p, s2)

            out_dir = os.path.join(tmp, "lithology")
            res = generate_lithology_draft(
                [
                    {
                        "trial_name": "T1",
                        "dem_path": dem_p,
                        "stratum_path": s1_p,
                        "side": SIDE_BELOW,
                        "unit_name": "Intrusion",
                        "fill_color": "#F28B82",
                        "outcrop_points": [(20.0, 50.0)],
                    },
                    {
                        "trial_name": "T2",
                        "dem_path": dem_p,
                        "stratum_path": s2_p,
                        "side": SIDE_ABOVE,
                        "unit_name": "Fm_A",
                        "fill_color": "#AECBFA",
                    },
                ],
                base_unit={"unit_name": "Basement", "fill_color": "#D3D3D3"},
                output_dir=out_dir,
                min_polygon_area_m2=100.0,
                extrapolation_distance_m=30.0,
            )
            polys = res["polygons_layer"]
            lines = res["boundaries_layer"]
            self.assertTrue(polys.isValid())
            self.assertTrue(lines.isValid())

            areas = {f["unit_name"]: f.geometry().area() for f in polys.getFeatures()}
            self.assertAlmostEqual(areas["Intrusion"], 4000.0, delta=1.0)
            self.assertAlmostEqual(areas["Fm_A"], 3000.0, delta=1.0)
            self.assertAlmostEqual(areas["Basement"], 3000.0, delta=1.0)

            certainties = {f["line_certainty"] for f in lines.getFeatures()}
            self.assertEqual(certainties, {"solid", "dashed"})

    def test_dock_stack_controls(self):
        dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, dock)
        dock.lt_stack_table.setRowCount(0)
        dock._append_stack_row("Trial_01_A", SIDE_ABOVE, "UnitA", "#AECBFA")
        dock._append_stack_row("Trial_02_B", SIDE_BELOW, "UnitB", "#F28B82")
        dock.lt_stack_table.selectRow(1)
        dock._move_stack_row(-1)
        data = dock._lithology_stack_data()
        self.assertEqual([e["unit_name"] for e in data["stack"]], ["UnitB", "UnitA"])

    def test_lithology_export_attaches_three_attributes_and_footer_warns(self):
        from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
        from geol_route_mapper.core.exporter import export_layers_to_vector

        layer = QgsVectorLayer("Polygon?crs=EPSG:6676&field=unit_name:string", "Lithology_Polygons", "memory")
        feat = QgsFeature(layer.fields())
        feat.setGeometry(QgsGeometry.fromWkt("POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))"))
        feat.setAttributes(["Fm_A"])
        layer.dataProvider().addFeatures([feat])

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            paths = export_layers_to_vector([layer], tmp, driver_name="GeoJSON")
            out = QgsVectorLayer(paths[0], "exported", "ogr")
            names = {f.name() for f in out.fields()}
            self.assertTrue({"unit_name", "fill_color", "line_certainty"}.issubset(names))

        dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, dock)
        QgsProject.instance().setFileName("")
        dock._update_unsaved_warning()
        self.assertFalse(dock.unsaved_warning_bar.isHidden())
        QgsProject.instance().setFileName("C:/tmp/sample.qgz")
        dock._update_unsaved_warning()
        self.assertTrue(dock.unsaved_warning_bar.isHidden())
        QgsProject.instance().setFileName("")


if __name__ == "__main__":
    unittest.main()
