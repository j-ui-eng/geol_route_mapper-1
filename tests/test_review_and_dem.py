# -*- coding: utf-8 -*-
"""DEM selection (T-049), review record (T-050) and line colours (T-051)."""

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_coordinates_and_trials as coords  # noqa: E402  (starts QGIS)

from osgeo import gdal  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402

from geol_route_mapper.core import basemap_generator  # noqa: E402


class TestReviewAndDem(unittest.TestCase):
    setUp = coords.TestDockLatLon.setUp

    def _raster(self, name, kind=gdal.GDT_Byte, bands=1):
        path = os.path.join(self.tmp, f"{name}.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 10, 10, bands, kind)
        ds.SetGeoTransform((-44000, 10, 0, 28500, 0, -10))
        ds = None
        return QgsRasterLayer(path, name)

    def test_only_dems_are_offered(self):
        from geol_route_mapper.ui import main_dock

        early = self._raster("hillshade", gdal.GDT_Float32)
        QgsProject.instance().addMapLayer(early)
        dock = main_dock.GeolRouteMapperDockWidget(MagicMock())
        late = [self._raster("shade"), self._raster("photo", bands=3)]
        QgsProject.instance().addMapLayers(late)
        combo = dock.dem_combo
        self.assertEqual([combo.layer(i).name() for i in range(combo.count())], ["dem6676"])
        self.assertIs(dock.st_dem_combo, dock.bm_dem_combo)

    def test_review_record(self):
        from geol_route_mapper.ui import main_dock

        dock = main_dock.GeolRouteMapperDockWidget(MagicMock())
        dock.dem_combo.setLayer(self.dem)
        trials = os.path.join(self.tmp, "trials")
        messages = []
        with patch.object(main_dock, "default_trials_dir", lambda: trials), patch.object(
            main_dock, "notify_user", lambda *a, **k: messages.append(a[2])
        ):
            main_dock.log_error("sample failure", ValueError("boom"))
            dock.review_comment.setText("線がずれる")
            dock.pl_z0.setValue(123)
            dock._on_save_review()
        self.assertIn("記録しました", messages[-1])
        root = os.path.join(trials, "outputs", "review")
        folder = os.path.join(root, os.listdir(root)[0])
        self.assertIn("panel.png", os.listdir(folder))
        with open(os.path.join(folder, "review.md"), encoding="utf-8") as f:
            self.assertIn("線がずれる", f.read())
        with open(os.path.join(folder, "info.json"), encoding="utf-8") as f:
            info = json.load(f)
        self.assertEqual(info["inputs"]["pl_z0"], 123)
        self.assertEqual(info["dem"]["min_max_approx"], [900.0, 999.0])
        self.assertTrue(any("boom" in m for m in info["messages"]))

    def test_line_colours(self):
        layer = QgsVectorLayer("LineString?crs=EPSG:6676&field=ELEV:double", "c", "memory")
        basemap_generator.style_contour_layer(layer)
        rules = layer.renderer().rootRule().children()
        self.assertEqual({r.symbol().color().name() for r in rules}, {"#000000"})


if __name__ == "__main__":
    unittest.main()
