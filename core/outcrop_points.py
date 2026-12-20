# -*- coding: utf-8 -*-
"""The outcrops a trial was built from, with their misfit to the modeled surface."""

import numpy as np
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor
from osgeo import gdal
from qgis.core import (
    Qgis,
    QgsField,
    QgsRuleBasedRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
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

from .boundary_rows import (
    DIP, KIND, KIND_BOUNDARY, LABEL, STRIKE, TABLE_ROW, X, Y, Z,
    default_attitude_labels, normalise_rows, reference_rows, target_rows,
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


def trial_attitudes(trial_data, grid_params=None):
    """Readings a boundary trial followed, as dicts (``no`` is the table row).

    ``grid_params`` are the params after the azimuth correction (they turn the symbols);
    without them the stored strikes are used. Other modes have no such readings.
    """
    if trial_data["mode"] != "boundary":
        return []
    params = trial_data["params"]
    rows = normalise_rows(params.get("outcrops") or [])
    target = params.get("target_boundary", "")
    labels = params.get("attitude_labels")
    if labels is None:
        labels = default_attitude_labels(rows, target)
    used = reference_rows(rows, labels)
    grid_rows = {r[TABLE_ROW]: r for r in normalise_rows((grid_params or params).get("outcrops") or [])}
    return [
        {
            "no": row[TABLE_ROW], "x": row[X], "y": row[Y], "z": row[Z], "strike": row[STRIKE],
            "dip": row[DIP], "unit": row[LABEL], "kind": row[KIND],
            "grid_strike": grid_rows[row[TABLE_ROW]][STRIKE],
        }
        for row in used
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


# Colours of the attitude marks: ordinary reading, boundary reading, flagged reading.
COLOUR_UNIT, COLOUR_BOUNDARY, COLOUR_FLAGGED = "#333333", "#1E5AA8", "#D95F02"
KIND_TEXT = {"boundary": "境界", "attitude": "姿勢"}
FLAG_OK = "正常"


def _attitude_symbol(colour="#000000", width=0.5):
    """Dot with a strike bar and a dip tick, turned by ``symbol_strike``."""
    symbol = QgsMarkerSymbol.createSimple(
        {"name": "circle", "color": colour, "outline_color": "#FFFFFF", "size": "2"}
    )
    for size, turn, offset in ((7.0, 0, "0,0"), (2.5, 90, "0,-1.25")):
        tick = QgsSimpleMarkerSymbolLayer.create(
            {"name": "line", "outline_color": colour, "outline_width": str(width),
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


def _attitude_renderer():
    """Three rules: flagged (orange) first, then boundary readings (blue, thicker), then the rest."""
    root = QgsRuleBasedRenderer.Rule(None)
    for label, expression, colour, width in (
        ("外れ値・向きミス疑い", f'"flag" <> \'{FLAG_OK}\'', COLOUR_FLAGGED, 0.8),
        # Rules are all drawn when they match, so each one excludes the flagged readings.
        ("境界露頭の姿勢", f'"kind" = \'{KIND_TEXT["boundary"]}\' AND "flag" = \'{FLAG_OK}\'', COLOUR_BOUNDARY, 0.8),
        ("層内の姿勢", "ELSE", COLOUR_UNIT, 0.5),
    ):
        root.appendChild(QgsRuleBasedRenderer.Rule(_attitude_symbol(colour, width), 0, 0, expression, label))
    return QgsRuleBasedRenderer(root)


def _attitude_labeling():
    """Small labels with a halo, put around the point where there is room."""
    settings = QgsPalLayerSettings()
    settings.fieldName = "label"
    settings.dist = 1.5
    settings.placement = getattr(
        getattr(Qgis, "LabelPlacement", None), "AroundPoint", None
    ) or QgsPalLayerSettings.AroundPoint
    text = QgsTextFormat()
    text.setSize(8)
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    buffer.setColor(QColor("#FFFFFF"))
    text.setBuffer(buffer)
    settings.setFormat(text)
    return QgsVectorLayerSimpleLabeling(settings)


def create_attitude_layer(marks, crs, name, outlier_checks=None):
    """Point layer with a strike bar and dip tick per reading (see ``trial_attitudes``).

    ``outlier_checks`` (from the model) adds ``weight``, ``type_weight``, ``theta_loo_deg``
    and ``flag`` to each point, found by table row.
    """
    layer = QgsVectorLayer(
        "Point?field=no:integer&field=elev_m:double&field=strike:double&field=dip:double"
        "&field=unit:string(32)&field=kind:string(8)&field=weight:double&field=type_weight:double"
        "&field=theta_loo_deg:double&field=flag:string(16)&field=label:string(48)"
        "&field=symbol_strike:double",
        name,
        "memory",
    )
    layer.setCrs(QgsCoordinateReferenceSystem(crs))
    checks = {i["no"]: i for i in (outlier_checks or {}).get("items", [])}
    features = []
    for mark in marks:
        check = checks.get(mark["no"], {})
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(mark["x"], mark["y"])))
        feature.setAttributes([
            mark["no"], mark["z"], mark["strike"], mark["dip"], mark["unit"], KIND_TEXT[mark["kind"]],
            check.get("weight"), check.get("type_weight"), check.get("theta_loo_deg"),
            check.get("flag") or FLAG_OK, f"{mark['unit']} {mark['dip']:.0f}°", mark["grid_strike"],
        ])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    layer.setRenderer(_attitude_renderer())
    layer.setLabeling(_attitude_labeling())
    layer.setLabelsEnabled(True)
    return layer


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


MAP_TIP = (
    '<b>[% "label" %]</b>　[% "kind" %]<br>'
    '走向 [% "strike" %]°　傾斜 [% "dip" %]°<br>[% coalesce("name", \'\') %]'
)


def style_input_layer(layer):
    """T marks and a hover text for a point layer of readings (fields ``strike``, ``dip``, ``kind``, ``label``).

    ``kind`` is ``boundary`` or ``attitude`` (or ``境界`` / ``姿勢``). The strike is shown as
    it is stored; a virtual field ``symbol_strike`` carries it to the symbol. Returns the layer.
    """
    if layer.fields().indexFromName("symbol_strike") < 0:
        layer.addExpressionField('"strike"', QgsField("symbol_strike", QVariant.Double))
    root = QgsRuleBasedRenderer.Rule(None)
    boundary = "\"kind\" IN ('boundary', '境界')"
    for label, expression, colour, width in (
        ("境界露頭", boundary, COLOUR_BOUNDARY, 0.8),
        ("層内の姿勢", "ELSE", COLOUR_UNIT, 0.5),
    ):
        root.appendChild(QgsRuleBasedRenderer.Rule(_attitude_symbol(colour, width), 0, 0, expression, label))
    layer.setRenderer(QgsRuleBasedRenderer(root))
    layer.setMapTipTemplate(MAP_TIP)
    layer.setDisplayExpression('"label"')
    return layer
