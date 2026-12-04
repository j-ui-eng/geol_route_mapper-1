# -*- coding: utf-8 -*-
"""Curved methods must reproduce a plane; streams can be skipped."""

import math
import unittest
from unittest.mock import MagicMock

import numpy as np
from qgis.core import QgsProject
from qgis.PyQt import sip
from scipy.interpolate import Rbf

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core.interpolation import detrended
from geol_route_mapper.ui.main_dock import CURVED_METHODS, GeolRouteMapperDockWidget

XY = [(0, 0), (900, 100), (300, 800), (1100, 900), (600, 400), (100, 600)]


class TestPositionOnlyMethods(unittest.TestCase):
    def test_a_tilted_plane_is_reproduced_far_from_the_data(self):
        def truth(x, y):
            return 1000.0 - math.tan(math.radians(10)) * x + 0.05 * y

        points = [(x, y, truth(x, y)) for x, y in XY]
        far_x, far_y = np.array([-2000.0, 3000.0]), np.array([2500.0, -1500.0])
        for function in ("thin_plate", "multiquadric", "cubic", "linear"):
            surface = detrended(points, lambda x, y, r: Rbf(x, y, r, function=function))
            np.testing.assert_allclose(surface(far_x, far_y), truth(far_x, far_y), atol=1e-6)

    def test_folded_points_are_still_honoured(self):
        points = [(x, y, 1000.0 + 50.0 * math.sin(x / 300.0)) for x, y in XY]
        for function in ("thin_plate", "multiquadric", "cubic", "linear"):
            surface = detrended(points, lambda x, y, r: Rbf(x, y, r, function=function))
            for x, y, z in points:
                self.assertAlmostEqual(float(surface(x, y)), z, places=4)


class TestPanel(unittest.TestCase):
    def test_every_method_shows_its_explanation_and_streams_can_be_off(self):
        QgsProject.instance().clear()
        dock = GeolRouteMapperDockWidget(MagicMock())
        self.addCleanup(sip.delete, dock)
        for key, _, hint in CURVED_METHODS:
            dock.cv_method_combo.setCurrentIndex(dock.cv_method_combo.findData(key))
            self.assertEqual(dock.cv_method_hint.text(), hint)
        dock.bm_extract_streams.setChecked(False)
        self.assertFalse(dock.bm_stream_threshold.isEnabled())
        self.assertFalse(dock._input_state()["streams"])


if __name__ == "__main__":
    unittest.main()
