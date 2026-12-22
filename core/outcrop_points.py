# -*- coding: utf-8 -*-
"""The outcrops a trial was built from, with their misfit to the modeled surface."""

import zlib

import numpy as np
from osgeo import gdal
from qgis.core import (
    QgsRuleBasedRenderer,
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
    DIP, KIND, LABEL, STRIKE, TABLE_ROW, X, Y, Z,
    default_attitude_labels, normalise_rows, reference_rows, target_rows,
)
from .structure_modeler import _bilinear_sample
from .utils import make_field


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
COLOUR_UNIT, COLOUR_BOUNDARY, COLOUR_FLAGGED = "#4D4D4D", "#111111", "#D95F02"
# One colour per unit (colour-blind safe, none orange: orange means "check this reading").
# The unit is told by colour, so A is always blue and B always green; a boundary is black.
UNIT_PALETTE = ("#0072B2", "#009E73", "#CC79A7", "#56B4E9", "#7B3294", "#8C564B", "#B8860B", "#2C7FB8")


def label_colour(label, kind=None):
    """Colour of a reading: black for a boundary, else the unit's own colour (A blue, B green, ...)."""
    label = str(label or "").strip()
    if kind in ("boundary", "境界") or "/" in label:
        return COLOUR_BOUNDARY
    if not label:
        return COLOUR_UNIT
    first = label[0].upper()
    index = ord(first) - ord("A") if "A" <= first <= "Z" else zlib.crc32(label.encode("utf-8"))
    return UNIT_PALETTE[index % len(UNIT_PALETTE)]


def _quoted(text):
    return "'" + str(text).replace("'", "''") + "'"
KIND_TEXT = {"boundary": "境界", "attitude": "姿勢"}
FLAG_OK = "正常"


CORRECTION_VARIABLE = "grm_azimuth_correction"
INPUT_STRIKE_EXPRESSION = f'"strike" + coalesce(@{CORRECTION_VARIABLE}, 0)'
# The marks of a trial turn by the strike as entered plus the published correction, so they
# follow the declination in Tab 2 the same way a readings layer does.
TRIAL_STRIKE_EXPRESSION = INPUT_STRIKE_EXPRESSION
TRIAL_MARK_PREFIXES = ("Attitudes_Trial_", "Outcrops_Trial_")


# Beds this close to level or upright get their own mark (the usual map symbols).
HORIZONTAL_MAX_DIP, VERTICAL_MIN_DIP = 0.5, 89.5
_DIP = "attribute(@feature, 'dip')"  # NULL on a layer without a dip field: the ordinary mark
_LEVEL = f"coalesce({_DIP} <= {HORIZONTAL_MAX_DIP}, false)"
_UPRIGHT = f"coalesce({_DIP} >= {VERTICAL_MIN_DIP}, false)"


def _attitude_symbol(colour="#000000", width=0.5, strike_field="symbol_strike", strike_expression=None):
    """Dot with a strike bar and a dip tick, turned by ``strike_expression`` (default: the field).

    Horizontal beds are drawn as an upright cross (no direction), vertical beds with the tick
    on both sides of the bar.
    """
    turn_by = strike_expression or f'coalesce("{strike_field}", 0)'

    symbol = QgsMarkerSymbol.createSimple(
        {"name": "circle", "color": colour, "outline_color": "#FFFFFF", "size": "2"}
    )
    for size, turn, offset in ((7.0, 0, "0,0"), (2.5, 90, "0,-1.25")):
        tick = QgsSimpleMarkerSymbolLayer.create(
            {"name": "line", "outline_color": colour, "outline_width": str(width),
             "size": str(size), "offset": offset}
        )
        # An unknown attitude draws no bar (size 0).
        length = f"CASE WHEN {_LEVEL} THEN 7.0 WHEN {_UPRIGHT} THEN 5.0 ELSE {size} END" if turn else str(size)
        tick.setDataDefinedProperty(
            QgsSymbolLayer.PropertySize,
            QgsProperty.fromExpression(f'if("{strike_field}" IS NULL, 0, {length})'),
        )
        tick.setDataDefinedProperty(
            QgsSymbolLayer.PropertyAngle,
            QgsProperty.fromExpression(f'if({_LEVEL}, 0, {turn_by}) + {turn}'),
        )
        if turn:
            tick.setDataDefinedProperty(
                QgsSymbolLayer.PropertyOffset,
                QgsProperty.fromExpression(f"if({_LEVEL} OR {_UPRIGHT}, '0,0', '{offset}')"),
            )
        symbol.appendSymbolLayer(tick)
    return symbol


def _trial_symbol(colour, width):
    return _attitude_symbol(colour, width, "strike", TRIAL_STRIKE_EXPRESSION)


def _attitude_renderer(units=()):
    """Flagged readings (orange) first, then boundary readings (black), then one rule per unit."""
    root = QgsRuleBasedRenderer.Rule(None)
    rules = [
        ("Flagged (outlier / direction)", f'"flag" <> \'{FLAG_OK}\'', COLOUR_FLAGGED, 0.8),
        # Rules are all drawn when they match, so each one excludes the flagged readings.
        ("Boundary outcrop", f'"kind" = \'{KIND_TEXT["boundary"]}\' AND "flag" = \'{FLAG_OK}\'', COLOUR_BOUNDARY, 0.8),
    ]
    for unit in sorted({u for u in units if "/" not in u}):  # boundary readings have their own rule
        rules.append((f"Attitude {unit}", f'"unit" = {_quoted(unit)} AND "kind" <> \'{KIND_TEXT["boundary"]}\' AND "flag" = \'{FLAG_OK}\'', label_colour(unit), 0.5))
    rules.append(("Other attitudes", "ELSE", COLOUR_UNIT, 0.5))
    for label, expression, colour, width in rules:
        root.appendChild(QgsRuleBasedRenderer.Rule(_trial_symbol(colour, width), 0, 0, expression, label))
    return QgsRuleBasedRenderer(root)


OUTCROP_TIP = (
    '<b>露頭 [% "no" %] 行目</b><br>走向 [% coalesce("strike", \'―\') %]°　傾斜 [% coalesce("dip", \'―\') %]°<br>'
    '標高 [% round("elev_m", 1) %] m　モデル面 [% coalesce(round("surface_m", 1), \'―\') %] m'
    '　差 [% coalesce(round("misfit_m", 2), \'―\') %] m'
)

ATTITUDE_TIP = (
    '<b>[% "unit" %]</b>　[% "kind" %]　[% "no" %] 行目<br>'
    '走向 [% "strike" %]°　傾斜 [% "dip" %]°　標高 [% round("elev_m", 1) %] m<br>'
    '重み [% round("weight", 2) %]　[% "flag" %]'
)


def create_attitude_layer(marks, crs, name, outlier_checks=None):
    """Point layer with a strike bar and dip tick per reading (see ``trial_attitudes``).

    ``outlier_checks`` (from the model) adds ``weight``, ``type_weight``, ``theta_loo_deg``
    and ``flag`` to each point, found by table row.
    """
    layer = QgsVectorLayer(
        "Point?field=no:integer&field=elev_m:double&field=strike:double&field=dip:double"
        "&field=unit:string(32)&field=kind:string(8)&field=weight:double&field=type_weight:double"
        "&field=theta_loo_deg:double&field=flag:string(16)&field=label:string(48)",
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
            check.get("flag") or FLAG_OK, f"{mark['unit']} {mark['dip']:.0f}°",
        ])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    layer.setRenderer(_attitude_renderer(m["unit"] for m in marks))
    layer.setLabelsEnabled(False)  # the numbers are in the hover text, the unit is the colour
    layer.setMapTipTemplate(ATTITUDE_TIP)
    layer.setDisplayExpression('"label"')
    return layer


def create_outcrop_layer(outcrops, stratum_path, crs, name, modeled=None):
    """Point layer of ``outcrops``; ``misfit_m`` is outcrop minus surface elevation.

    ``modeled`` gives the surface elevations when a model can compute them exactly at
    the points; otherwise they are read from the raster.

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
    surface = surface_elevations(stratum_path, outcrops) if modeled is None else modeled
    for number, ((x, y, z, strike, dip), modeled) in enumerate(
        zip(outcrops, surface), start=1
    ):
        known = not np.isnan(modeled)
        misfit = float(z - modeled) if known else None
        if known:
            worst = abs(misfit) if worst is None else max(worst, abs(misfit))
        label = str(number)  # the numbers are in the hover text
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        feature.setAttributes(
            [number, z, strike, dip, float(modeled) if known else None, misfit, label]
        )
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()

    layer.setRenderer(QgsSingleSymbolRenderer(_trial_symbol("#000000", 0.5)))
    settings = QgsPalLayerSettings()
    settings.fieldName = "label"
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.setMapTipTemplate(OUTCROP_TIP)
    layer.setDisplayExpression('"no"')
    return layer, worst


MAP_TIP = (
    '<b>[% "label" %]</b>　[% "kind" %]<br>'
    '走向 [% "strike" %]°　傾斜 [% "dip" %]°<br>[% coalesce("name", \'\') %]'
)


def publish_azimuth_correction(correction_deg):
    """Store the azimuth correction (declination and grid convergence) as a project variable.

    A layer of readings and the marks of every trial turn their symbols by this value, so
    they all follow the declination in Tab 2 and lie on top of each other.
    """
    from qgis.core import QgsExpressionContextUtils, QgsProject, QgsVectorLayer

    project = QgsProject.instance()
    QgsExpressionContextUtils.setProjectVariable(project, CORRECTION_VARIABLE, float(correction_deg))
    for layer in project.mapLayers().values():  # a changed variable does not redraw by itself
        if isinstance(layer, QgsVectorLayer) and layer.name().startswith(TRIAL_MARK_PREFIXES):
            layer.triggerRepaint()


def refresh_input_symbols(layer):
    """Make an existing readings layer follow the published correction. True if it was changed."""
    index = layer.fields().indexFromName("symbol_strike")
    if index < 0 or layer.fields().indexFromName("strike") < 0:
        return False
    if layer.fields().fieldOrigin(index) != layer.fields().OriginExpression:
        return False
    layer.updateExpressionField(index, INPUT_STRIKE_EXPRESSION)
    return True


def style_input_layer(layer):
    """T marks and a hover text for a point layer of readings (fields ``strike``, ``dip``, ``kind``, ``label``).

    ``kind`` is ``boundary`` or ``attitude`` (or ``境界`` / ``姿勢``). The strike is shown as
    it is entered; a virtual field ``symbol_strike`` carries it, turned by the published azimuth correction
    (project variable ``grm_azimuth_correction``), to the symbol so it lies on the trial's own marks. Returns the layer.
    """
    if layer.fields().indexFromName("symbol_strike") < 0:
        layer.addExpressionField(INPUT_STRIKE_EXPRESSION, make_field("symbol_strike", "double"))
    root = QgsRuleBasedRenderer.Rule(None)
    boundary = "\"kind\" IN ('boundary', '境界')"
    labels = sorted({str(v) for v in layer.uniqueValues(layer.fields().indexFromName("label")) if v})
    rules = [("Boundary outcrop", boundary, COLOUR_BOUNDARY, 0.8)]
    rules += [
        (f"Attitude {label}", f'"label" = {_quoted(label)} AND NOT ({boundary})', label_colour(label), 0.5)
        for label in labels if "/" not in label
    ]
    rules.append(("Other attitudes", "ELSE", COLOUR_UNIT, 0.5))
    for label, expression, colour, width in rules:
        root.appendChild(QgsRuleBasedRenderer.Rule(_attitude_symbol(colour, width), 0, 0, expression, label))
    layer.setRenderer(QgsRuleBasedRenderer(root))
    layer.setMapTipTemplate(MAP_TIP)
    layer.setDisplayExpression('"label"')
    return layer
