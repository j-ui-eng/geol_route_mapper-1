"""1 m contours: off on the canvas, drawn by the print layout."""
import unittest

from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsVectorLayer,
)

from geol_route_mapper.core import basemap_generator as bg
from geol_route_mapper.core import print_layout


def _contours():
    layer = QgsVectorLayer("LineString?crs=EPSG:6676&field=ELEV:double", "Contours_1m", "memory")
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt("LineString(0 0, 100 100)"))
    feature.setAttributes([3.0])
    layer.dataProvider().addFeatures([feature])
    bg.style_contour_layer(layer, 50.0, main_interval=10.0, aux_interval=1.0)
    return layer


def _aux_active(layer):
    return [rule.active() for rule in bg._aux_rules(layer)]


class TestFineContours(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()

    def setUp(self):
        self.project = QgsProject.instance()
        self.project.clear()
        self.layer = _contours()
        self.project.addMapLayer(self.layer)

    def tearDown(self):
        self.project.clear()

    def _map(self, **kwargs):
        layout = print_layout.create_print_layout(
            self.project, (0, 0, 500, 500), QgsCoordinateReferenceSystem("EPSG:6676"), **kwargs
        )
        from qgis.core import QgsLayoutItemMap

        return next(item for item in layout.items() if isinstance(item, QgsLayoutItemMap))

    def _printed(self, map_item):
        """Whether the style the map uses has the auxiliary rule switched on."""
        copy = self.layer.clone()
        xml = map_item.layerStyleOverrides().get(self.layer.id())
        if xml:
            from qgis.core import QgsMapLayerStyle

            QgsMapLayerStyle(xml).writeToLayer(copy)
        return _aux_active(copy)

    def test_off_on_screen_on_in_print(self):
        self.assertEqual(_aux_active(self.layer), [False])
        for layers in ([self.layer], None):
            map_item = self._map(layers=layers)
            self.assertTrue(map_item.keepLayerStyles())
            self.assertEqual(self._printed(map_item), [True])
        self.assertEqual(_aux_active(self.layer), [False])

    def test_left_out_on_request_even_when_shown_on_screen(self):
        bg._aux_rules(self.layer)[0].setActive(True)
        self.assertEqual(self._printed(self._map(layers=[self.layer], fine_contours=False)), [False])
        self.assertEqual(_aux_active(self.layer), [True])

    def test_the_choice_is_locked_into_the_map_even_when_it_matches_the_screen(self):
        map_item = self._map(layers=[self.layer], fine_contours=False)
        self.assertTrue(map_item.keepLayerStyles())
        bg._aux_rules(self.layer)[0].setActive(True)
        self.assertEqual(self._printed(map_item), [False])

    def test_choice_on_screen_survives_a_new_basemap(self):
        bg.create_basemap_groups(self.layer)
        bg._aux_rules(self.layer)[0].setActive(True)
        fresh = _contours()
        bg.create_basemap_groups(fresh)
        self.assertEqual(_aux_active(fresh), [True])


if __name__ == "__main__":
    unittest.main()
