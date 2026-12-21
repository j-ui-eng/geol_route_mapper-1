# -*- coding: utf-8 -*-
"""Model registry contract and the single declination setting."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_structure_modeler as base  # noqa: E402  (starts QGIS)

from geol_route_mapper.core.azimuth import azimuth_correction, corrected_params  # noqa: E402
from geol_route_mapper.core.models import MODELS, get_model  # noqa: E402
from geol_route_mapper.core.models.base import StructureModel  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem  # noqa: E402


class RegistryTest(unittest.TestCase):
    def test_every_model_follows_the_contract(self):
        self.assertEqual(set(MODELS), {"planar", "curved", "boundary"})
        for key, model in MODELS.items():
            self.assertIsInstance(model, StructureModel)
            self.assertEqual(model.id, key)
            self.assertTrue(model.label)

    def test_unknown_mode_is_refused(self):
        with self.assertRaisesRegex(ValueError, "対応していません"):
            get_model("thin_plate")

    def test_planar_and_curved_validation(self):
        planar = {"x0": 0.0, "y0": 0.0, "z0": 0.0, "strike_deg": 90.0, "dip_deg": 30.0}
        get_model("planar").validate(planar)
        with self.assertRaises(ValueError):
            get_model("planar").validate({**planar, "dip_deg": 90.0})
        with self.assertRaises(ValueError):
            get_model("curved").validate({"outcrop_attitudes": []})

    def test_models_build_a_raster(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            dem = os.path.join(tmp, "dem.tif")
            base._create_v_valley_dem(dem)
            out = os.path.join(tmp, "p.tif")
            get_model("planar").build(
                dem, out, {"x0": 500.0, "y0": 500.0, "z0": 200.0, "strike_deg": 90.0, "dip_deg": 20.0}
            )
            self.assertTrue(os.path.isfile(out))
            out2 = os.path.join(tmp, "c.tif")
            get_model("curved").build(
                dem, out2, {"outcrop_attitudes": [[300.0, 500.0, 200.0, 90.0, 20.0],
                                                  [700.0, 500.0, 200.0, 90.0, 25.0]]}
            )
            self.assertTrue(os.path.isfile(out2))


class DeclinationTest(unittest.TestCase):
    def test_one_correction_rotates_both_models(self):
        crs = QgsCoordinateReferenceSystem("EPSG:32654")
        # Zone 54 central meridian is 141 E, so x=500000 has no convergence.
        correction = azimuth_correction(8.0, 500000.0, 4000000.0, crs)
        self.assertAlmostEqual(correction, -8.0, delta=0.01)
        planar = corrected_params("planar", {"strike_deg": 30.0, "dip_deg": 20.0}, correction)
        self.assertAlmostEqual(planar["strike_deg"], 22.0, delta=0.01)
        curved = corrected_params(
            "curved", {"outcrop_attitudes": [[0, 0, 0, 5.0, 20.0]]}, correction
        )
        self.assertAlmostEqual(curved["outcrop_attitudes"][0][3], 357.0, delta=0.01)

    def test_zero_declination_leaves_strikes_alone_on_the_central_meridian(self):
        crs = QgsCoordinateReferenceSystem("EPSG:32654")
        self.assertAlmostEqual(azimuth_correction(0.0, 500000.0, 4000000.0, crs), 0.0, delta=0.01)


if __name__ == "__main__":
    unittest.main()
