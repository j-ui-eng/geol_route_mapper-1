# -*- coding: utf-8 -*-
"""Read outcrop attitudes from point features."""

import math

from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject, QgsWkbTypes

from .attitude import CONVENTION_JAPANESE, parse_attitude

FIELD_CANDIDATES = {
    "elevation": ("elevation", "elev", "z", "標高"),
    "strike": ("strike", "走向"),
    "dip": ("dip", "傾斜"),
    "attitude": ("attitude", "姿勢", "走向傾斜"),
    "raw_lithology": ("raw_lithology", "raw_lith", "lithology", "rock_name", "rock", "観察岩相", "岩相"),
    "unit_label": ("unit_label", "unit", "unit_id", "formation", "stratum", "地層名", "ユニット"),
    "role": ("role", "point_type", "種別"),
}


def normalize_role(value):
    """Normalize point role text to ``'boundary'`` or ``'dip_only'``."""
    text = str(value or "").strip().lower()
    if text in ("dip_only", "dip-only", "dip", "層内", "層内(傾きのみ)"):
        return "dip_only"
    return "boundary"


def guess_fields(field_names):
    """Map each role to the first matching field name (case-insensitive) or None."""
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
    layer, features, target_crs, fields, convention, elevation_of=None, include_metadata=False
):
    """Convert point features to RHR outcrops in ``target_crs``.

    Args:
        fields (dict): ``elevation`` plus ``strike``/``dip``, or ``attitude``
            (single Japanese text field, used when ``strike`` is None).
        convention (str): One of the ``attitude.CONVENTION_*`` values.
        elevation_of: Optional ``f(x, y) -> z or None`` used when there is no
            elevation field or its value is empty.

    Returns:
        tuple[list, list[str]]: Outcrops and one message per skipped feature.
    """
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
            if fields.get("strike"):
                strike, dip = parse_attitude(
                    _text(feat[fields["strike"]]),
                    _text(feat[fields["dip"]]) if fields.get("dip") else "",
                    convention,
                )
            else:
                strike, dip = parse_attitude(
                    _text(feat[fields["attitude"]]), "", CONVENTION_JAPANESE
                )
            if include_metadata:
                meta = {
                    "role": normalize_role(_text(feat[fields["role"]]))
                    if fields.get("role")
                    else "boundary",
                    "raw_lithology": _text(feat[fields["raw_lithology"]]).strip()
                    if fields.get("raw_lithology")
                    else "",
                    "unit_label": _text(feat[fields["unit_label"]]).strip()
                    if fields.get("unit_label")
                    else "",
                }
                outcrops.append((point.x(), point.y(), z, strike, dip, meta))
            else:
                outcrops.append((point.x(), point.y(), z, strike, dip))
        except Exception as exc:
            skipped.append(f"地物 {feat.id()}: {exc}")
    return outcrops, skipped
