# -*- coding: utf-8 -*-
"""GSI road fallback, without network access."""

import unittest
from unittest.mock import MagicMock, patch

from qgis.core import QgsCoordinateReferenceSystem, QgsRectangle

try:
    from test_structure_modeler import _create_v_valley_dem  # noqa: F401  (starts QGIS)
except ImportError:
    from tests.test_structure_modeler import _create_v_valley_dem  # noqa: F401

from geol_route_mapper.core import basemap_generator
from geol_route_mapper.core.gsi_roads import fetch_gsi_roads, tile_range


class TestGsiRoads(unittest.TestCase):
    def test_tile_range_covers_the_box(self):
        tiles = tile_range(138.0081, 36.2414, 138.0305, 36.2596)
        columns = {x for x, _ in tiles}
        rows = {y for _, y in tiles}
        self.assertEqual(len(tiles), len(columns) * len(rows))
        self.assertTrue(3 <= len(columns) <= 6 and 3 <= len(rows) <= 6, tiles)

    def test_outside_japan_is_refused(self):
        with self.assertRaises(ValueError):
            fetch_gsi_roads(
                QgsRectangle(10, 50, 10.01, 50.01), QgsCoordinateReferenceSystem("EPSG:4326")
            )

    def test_no_tiles_means_no_roads(self):
        with self.assertRaises(ValueError):
            fetch_gsi_roads(
                QgsRectangle(138.01, 36.25, 138.012, 36.252),
                QgsCoordinateReferenceSystem("EPSG:4326"),
                download=lambda url, timeout: None,
            )

    def test_download_failure_leaves_the_file_fallback(self):
        dem = MagicMock()
        with patch.object(basemap_generator, "fetch_gsi_roads", side_effect=OSError("offline")):
            self.assertIsNone(basemap_generator._gsi_substitute(dem, 5, None))


if __name__ == "__main__":
    unittest.main()
