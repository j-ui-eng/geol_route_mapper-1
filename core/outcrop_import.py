# -*- coding: utf-8 -*-
"""Read outcrop attitudes from point features."""

import math

from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject, QgsWkbTypes

from .attitude import CONVENTION_JAPANESE, parse_attitude
from .boundary_rows import KIND_BOUNDARY, infer_kind

FIELD_CANDIDATES = {
    "elevation": ("elevation", "elev", "z", "標高"),
    "strike": ("strike", "走向"),
    "dip": ("dip", "傾斜"),
    "attitude": ("attitude", "姿勢", "走向傾斜"),
    "kind": ("kind", "種別"),
    "label": ("label", "区分", "unit", "unit_label"),
}


def guess_fields(field_names):
    """Map each field to the first matching field name (case-insensitive) or None."""
    lower = {name.lower(): name for name in field_names}
    return {
        role: next((lower[c] for c in candidates if c in lower), None)
        for role, candidates in FIELD_CANDIDATES.items()
    }


def _text(value):
    """Attribute value as text; NULL becomes an empty string."""
    if value is None or (hasattr(value, "isNull") and value.isNull()):
        return ""
    return str(value)


def sample_dem(dem_layer, x, y, crs):
    """Elevation of the DEM cell under ``(x, y)`` in ``crs``, or None outside/NoData."""
    point = QgsCoordinateTransform(crs, dem_layer.crs(), QgsProject.instance()).transform(
        QgsPointXY(x, y)
    )
    value, ok = dem_layer.dataProvider().sample(point, 1)
    return float(value) if ok and math.isfinite(value) else None


def read_outcrops(
    layer, features, target_crs, fields, convention, elevation_of=None
):
    """Convert point features to RHR outcrops in ``target_crs``.

    Args:
        fields (dict): ``elevation`` plus ``strike``/``dip``, or ``attitude``
            (single Japanese text field, used when ``strike`` is None).
        convention (str): One of the ``attitude.CONVENTION_*`` values.
        elevation_of: Optional ``f(x, y) -> z or None`` used when there is no
            elevation field or its value is empty.

    A layer with a ``label`` or ``kind`` field gives 7-tuples ``(x, y, z, strike, dip,
    kind, label)`` for the boundary model: a missing kind is inferred from the label
    (``/`` means boundary), and a boundary may have no strike and dip (both None).
    Without those fields the tuples have 5 items.

    Returns:
        tuple[list, list[str]]: Outcrops and one message per skipped feature.
    """
    with_unit = bool(fields.get("label") or fields.get("kind"))
    transform = QgsCoordinateTransform(layer.crs(), target_crs, QgsProject.instance())
    outcrops, skipped = [], []
    for feat in sorted(features, key=lambda f: f.id()):
        try:
            geom = feat.geometry()
            if geom.isNull() or geom.isEmpty() or geom.type() != QgsWkbTypes.PointGeometry:
                raise ValueError("点ジオメトリがありません")
            if geom.isMultipart():
                parts = geom.asMultiPoint()
                if len(parts) != 1:
                    raise ValueError("複数の点を持つ地物です")
                point = parts[0]
            else:
                point = geom.asPoint()
            point = transform.transform(point)

            text = _text(feat[fields["elevation"]]) if fields.get("elevation") else ""
            if text == "" and elevation_of is not None:
                z = elevation_of(point.x(), point.y())
                if z is None:
                    raise ValueError("DEM の範囲外か NoData のため標高を取得できません")
                z = round(z, 2)
            else:
                z = float(text)
            if not math.isfinite(z):
                raise ValueError("標高が不正です")
            label = _text(feat[fields["label"]]).strip() if fields.get("label") else ""
            kind = infer_kind(_text(feat[fields["kind"]]) if fields.get("kind") else "", label)
            strike_text = _text(feat[fields["strike"]]) if fields.get("strike") else ""
            dip_text = _text(feat[fields["dip"]]) if fields.get("dip") else ""
            attitude_text = _text(feat[fields["attitude"]]) if fields.get("attitude") else ""
            blank = not (strike_text.strip() or dip_text.strip() or attitude_text.strip())
            if blank and kind == KIND_BOUNDARY:
                strike = dip = None  # a boundary point is a position anchor
            elif fields.get("strike"):
                strike, dip = parse_attitude(strike_text, dip_text, convention)
            else:
                strike, dip = parse_attitude(attitude_text, "", CONVENTION_JAPANESE)
            row = (point.x(), point.y(), z, strike, dip)
            outcrops.append((*row, kind, label) if with_unit else row)
        except Exception as exc:
            skipped.append(f"地物 {feat.id()}: {exc}")
    return outcrops, skipped
