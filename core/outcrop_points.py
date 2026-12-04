# -*- coding: utf-8 -*-
"""The outcrops a trial was built from, with their misfit to the modeled surface."""

import numpy as np
from osgeo import gdal
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)

from .structure_modeler import _bilinear_sample


def trial_outcrops(trial_data):
    """``(x, y, z, strike, dip)`` per input outcrop; unknown attitudes are None.

    A trial drawn from a strike line has no single reference outcrop.
    """
    params = trial_data["params"]
    if trial_data["mode"] == "planar":
        if params.get("line_xy"):
            return []
        return [tuple(params[key] for key in ("x0", "y0", "z0", "strike_deg", "dip_deg"))]
    attitudes = {
        (att[0], att[1]): (att[3], att[4])
        for att in params.get("outcrop_attitudes") or []
    }
    return [
        (x, y, z, *attitudes.get((x, y), (None, None)))
        for x, y, z in params.get("control_points") or []
    ]


def surface_elevations(raster_path, points):
    """Modeled surface elevation under each point (NaN outside the raster)."""
    dataset = gdal.Open(raster_path, gdal.GA_ReadOnly)
    if dataset is None:
        raise RuntimeError(f"Unable to open raster: {raster_path}")
    band = dataset.GetRasterBand(1)
    return _bilinear_sample(
        band.ReadAsArray().astype(np.float64),
        band.GetNoDataValue(),
        dataset.GetGeoTransform(),
        np.array([point[0] for point in points], dtype=np.float64),
        np.array([point[1] for point in points], dtype=np.float64),
    )


def create_outcrop_layer(outcrops, stratum_path, crs, name):
    """Point layer of ``outcrops``; ``misfit_m`` is outcrop minus surface elevation.

    Returns:
        tuple[QgsVectorLayer, float | None]: Layer and largest absolute misfit.
    """
    layer = QgsVectorLayer(
        "Point?field=no:integer&field=elev_m:double"
        "&field=strike:double&field=dip:double&field=surface_m:double"
        "&field=misfit_m:double&field=label:string(32)",
        name,
        "memory",
    )
    layer.setCrs(QgsCoordinateReferenceSystem(crs))
    features, worst = [], None
    surface = surface_elevations(stratum_path, outcrops)
    for number, ((x, y, z, strike, dip), modeled) in enumerate(
        zip(outcrops, surface), start=1
    ):
        known = not np.isnan(modeled)
        misfit = float(z - modeled) if known else None
        if known:
            worst = abs(misfit) if worst is None else max(worst, abs(misfit))
        label = str(number)
        if strike is not None:
            label += f": {strike:.0f}/{dip:.0f}"
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        feature.setAttributes(
            [number, z, strike, dip, float(modeled) if known else None, misfit, label]
        )
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()

    symbol = QgsMarkerSymbol.createSimple(
        {"name": "circle", "color": "#000000", "outline_color": "#FFFFFF", "size": "3"}
    )
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    settings = QgsPalLayerSettings()
    settings.fieldName = "label"
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    return layer, worst
