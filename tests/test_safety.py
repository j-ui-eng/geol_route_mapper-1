"""Names typed by the user and records meant to be shared."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from geol_route_mapper.core.persistence import safe_stem


class SafeStemTest(unittest.TestCase):
    def test_path_characters_are_replaced(self):
        folder = os.path.abspath(tempfile.gettempdir())
        for name in ("砂岩/泥岩", "..\\..\\x", "a:b*c?", "../../etc", "  ", ".."):
            with self.subTest(name=name):
                path = os.path.abspath(os.path.join(folder, f"{safe_stem(name)}_delta_z.tif"))
                self.assertEqual(os.path.dirname(path), folder)
        self.assertEqual(safe_stem("砂岩/泥岩"), "砂岩_泥岩")
        self.assertEqual(safe_stem("Trial_01_Model_Fold"), "Trial_01_Model_Fold")


if __name__ == "__main__":
    unittest.main()
