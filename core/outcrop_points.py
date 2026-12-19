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
    QgsProperty,
    QgsSimpleMarkerSymbolLayer,
    QgsSingleSymbolRenderer,
    QgsSymbolLayer,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)

from .boundary_rows import normalise_rows, target_rows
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
    if trial_data["mode"] == "boundary":
        rows = normalise_rows(params.get("outcrops") or [])
        return [tuple(row[:5]) for row in target_rows(rows, params.get("target_boundary", ""))]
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


def _attitude_symbol():
    """Dot with a strike bar and a dip tick, turned by ``symbol_strike``."""
    symbol = QgsMarkerSymbol.createSimple(
        {"name": "circle", "color": "#000000", "outline_color": "#FFFFFF", "size": "2"}
    )
    for size, turn, offset in ((7.0, 0, "0,0"), (2.5, 90, "0,-1.25")):
        tick = QgsSimpleMarkerSymbolLayer.create(
            {"name": "line", "outline_color": "#000000", "outline_width": "0.5",
             "size": str(size), "offset": offset}
        )
        # An unknown attitude draws no bar (size 0).
        tick.setDataDefinedProperty(
            QgsSymbolLayer.PropertySize,
            QgsProperty.fromExpression(f'if("symbol_strike" IS NULL, 0, {size})'),
        )
        tick.setDataDefinedProperty(
            QgsSymbolLayer.PropertyAngle,
            QgsProperty.fromExpression(f'coalesce("symbol_strike", 0) + {turn}'),
        )
        symbol.appendSymbolLayer(tick)
    return symbol


def create_outcrop_layer(outcrops, stratum_path, crs, name, grid_strikes=None, modeled=None):
    """Point layer of ``outcrops``; ``misfit_m`` is outcrop minus surface elevation.

    ``modeled`` gives the surface elevations when a model can compute them exactly at
    the points; otherwise they are read from the raster.

    Returns:
        tuple[QgsVectorLayer, float | None]: Layer and largest absolute misfit.
    """
    layer = QgsVectorLayer(
        "Point?field=no:integer&field=elev_m:double"
        "&field=strike:double&field=dip:double&field=surface_m:double"
        "&field=misfit_m:double&field=label:string(32)&field=symbol_strike:double",
        name,
        "memory",
    )
    layer.setCrs(QgsCoordinateReferenceSystem(crs))
    features, worst = [], None
    surface = surface_elevations(stratum_path, outcrops) if modeled is None else modeled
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
        grid = strike if grid_strikes is None else grid_strikes[number - 1]
        feature.setAttributes(
            [number, z, strike, dip, float(modeled) if known else None, misfit, label, grid]
        )
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()

    layer.setRenderer(QgsSingleSymbolRenderer(_attitude_symbol()))
    settings = QgsPalLayerSettings()
    settings.fieldName = "label"
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    return layer, worst
