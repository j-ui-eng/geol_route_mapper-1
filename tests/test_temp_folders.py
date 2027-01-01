# -*- coding: utf-8 -*-
"""Work folders in the temporary folder go once no layer reads them."""

import glob
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_survey_areas import RECT, _AreaCase  # noqa: E402  (starts QGIS)
import test_composition as tc  # noqa: E402
from test_scratch_output import _group_layers, no_dialogs  # noqa: E402

from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import QEvent  # noqa: E402

from geol_route_mapper.core import basemap_generator as bg  # noqa: E402


def _folders(prefix):
    return set(glob.glob(os.path.join(tempfile.gettempdir(), prefix + "*")))


def _folder_with_file(prefix):
    folder = tempfile.mkdtemp(prefix=prefix)
    open(os.path.join(folder, "work.tif"), "w").close()
    return folder


class TestRelease(_AreaCase):
    def test_an_unread_work_folder_goes_at_once(self):
        folder = _folder_with_file("geol_hyp_")
        bg.release_temp_folder(folder)
        self.assertFalse(os.path.exists(folder))

    def test_a_folder_a_layer_reads_stays_until_the_project_is_cleared(self):
        folder = tempfile.mkdtemp(prefix="geol_clip_")
        path = os.path.join(folder, "dem.tif")
        shutil.copy(self.dem.source(), path)
        layer = QgsRasterLayer(path, "read")
        QgsProject.instance().addMapLayer(layer)
        del layer
        bg.release_temp_folder(folder)
        self.assertTrue(os.path.isfile(path))
        QgsProject.instance().clear()
        self.assertFalse(os.path.exists(folder))

    def test_other_folders_are_left_alone(self):
        other = _folder_with_file("geol_other_")
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        nested = os.path.join(self.folder, "geol_hyp_nested")
        os.makedirs(nested)
        for folder in (other, nested):
            bg.release_temp_folder(folder)
            self.assertTrue(os.path.isdir(folder), folder)

    def test_a_basemap_of_a_range_leaves_no_clipped_dem(self):
        before = _folders("geol_clip_")
        options = bg.BasemapOptions(fetch_roads=False)
        bg.build_basemap(self.dem, options, extent=(RECT, "EPSG:6676"), folder=self.folder)
        self.assertEqual(_folders("geol_clip_") - before, set())
        for layer in QgsProject.instance().mapLayers().values():
            self.assertTrue(layer.isValid(), layer.name())

    def test_the_saved_project_reads_no_removed_folder(self):
        bg.build_basemap(
            self.dem, bg.BasemapOptions(fetch_roads=False), extent=(RECT, "EPSG:6676"), folder=self.folder
        )
        path = os.path.join(self.folder, "saved.qgz")
        project = QgsProject.instance()
        self.assertTrue(project.write(path))
        project.clear()
        self.assertTrue(project.read(path))
        vectors = [v for v in project.mapLayers().values() if isinstance(v, QgsVectorLayer)]
        self.assertTrue(vectors)
        self.assertEqual([v.name() for v in project.mapLayers().values() if not v.isValid()], [])

    def test_unload_and_clear_in_either_order_remove_a_kept_folder(self):
        source = self.dem.source()  # clear() deletes the DEM layer
        for unload_first in (True, False):
            folder = tempfile.mkdtemp(prefix="geol_clip_")
            path = os.path.join(folder, "dem.tif")
            shutil.copy(source, path)
            QgsProject.instance().addMapLayer(QgsRasterLayer(path, "read"))
            bg.release_temp_folder(folder)
            steps = [self.dock.disconnect_project, QgsProject.instance().clear]
            for step in steps if unload_first else reversed(steps):
                step()
            self.assertFalse(os.path.exists(folder), unload_first)
            bg.connect_scratch_cleanup()


class TestRunsLeaveNoWorkFolder(tc.CompositionCase):
    def test_a_composition_and_a_trial(self):
        self.load(tc.fs.UnconformityCase())
        before = _folders("geol_comp_") | _folders("geol_hyp_")
        with no_dialogs():
            composed = self.assert_ok(self.api.run_stratigraphy_model(dem="FoldDEM", smoothness="local"))
            trial = self.assert_ok(
                self.api.run_planar_model(
                    dem="FoldDEM", x0=1000.0, y0=1000.0, z0=900.0, strike_deg=0.0, dip_deg=10.0
                )
            )
        for name in (composed["group_name"], trial["group_name"]):
            layers = _group_layers(name)
            self.assertTrue(layers)
            for layer in layers:
                self.assertTrue(layer.isValid(), layer.name())
        QgsProject.instance().clear()  # a work folder still locked after its run goes now or next
        # what the event loop of QGIS does next: delete the layers, then try the folders again
        QgsApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QgsApplication.processEvents()
        self.assertEqual((_folders("geol_comp_") | _folders("geol_hyp_")) - before, set())


if __name__ == "__main__":
    unittest.main()
