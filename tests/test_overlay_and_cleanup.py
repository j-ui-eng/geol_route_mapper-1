# -*- coding: utf-8 -*-
"""Alpha overlay, setting unused files aside, and the typed attitude."""

import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock

from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt import sip

try:
    from test_structure_modeler import _create_v_valley_dem
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem

from geol_route_mapper.core.alpha_overlay import OVERLAY_ALPHAS, alpha_boundaries
from geol_route_mapper.core.attitude import format_japanese, parse_attitude
from geol_route_mapper.core.cleanup import find_unused, set_aside
from geol_route_mapper.core.persistence import persist_layers
from geol_route_mapper.ui.main_dock import GeolRouteMapperDockWidget


class TestOverlayAndCleanup(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.addCleanup(QgsProject.instance().clear)

    def test_one_saved_boundary_per_alpha(self):
        path = os.path.join(self.folder, "dem.tif")
        _create_v_valley_dem(path)
        dem = QgsRasterLayer(path, "dem")
        extent = dem.extent()
        height = dem.dataProvider().bandStatistics(1).mean
        points = [
            (
                extent.xMinimum() + extent.width() * fx,
                extent.center().y(),
                height,
                strike,
                20.0,
            )
            for fx, strike in ((0.3, 10.0), (0.7, 190.0))
        ]
        layers = alpha_boundaries(path, points, OVERLAY_ALPHAS, self.folder, "Trial_01_t")
        saved = persist_layers(layers, os.path.join(self.folder, "out"), "Trial_01_t")
        self.assertEqual(
            [layer.name() for layer in saved],
            [f"Boundary_alpha{a:.2f}_Trial_01_t" for a in OVERLAY_ALPHAS],
        )
        self.assertTrue(all(layer.isValid() for layer in saved))

    def test_only_unreferenced_files_are_moved(self):
        used = os.path.join(self.folder, "used.tif")
        _create_v_valley_dem(used)
        spare = os.path.join(self.folder, "spare.tif")
        _create_v_valley_dem(spare)
        section = os.path.join(self.folder, "section.tif")
        _create_v_valley_dem(section)
        os.makedirs(os.path.join(self.folder, "trials"))
        project = QgsProject.instance()
        project.addMapLayer(QgsRasterLayer(used, "used"))
        group = project.layerTreeRoot().addGroup("Model_a").addGroup("Trial_01_a")
        group.setCustomProperty("geol_route_mapper/profile_stratum", section)

        unused, total, freed = find_unused(self.folder)
        self.assertEqual([os.path.basename(p) for p in unused], ["spare.tif"])
        self.assertGreater(total, freed)
        target, failed = set_aside(unused, self.folder)
        self.assertEqual(failed, [])
        self.assertTrue(os.path.exists(os.path.join(target, "spare.tif")))
        self.assertTrue(os.path.exists(used) and os.path.exists(section))


class TestTypedAttitude(unittest.TestCase):
    def test_format_reads_back(self):
        for strike, dip in ((210.0, 50.0), (0.0, 20.0), (270.0, 10.0), (35.5, 45.0)):
            self.assertEqual(parse_attitude(*format_japanese(strike, dip)), (strike, dip))

    def test_typed_text_follows_the_values(self):
        QgsProject.instance().clear()
        dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, dock)
        dock.pl_attitude.setText("N30E 50W")
        dock._apply_planar_notation()
        self.assertEqual(dock.pl_attitude.text(), "N30E 50W")
        dock.pl_dip.setValue(20.0)
        self.assertEqual(dock.pl_attitude.text(), "N30E 20NW")


if __name__ == "__main__":
    unittest.main()
