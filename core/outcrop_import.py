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
    return _sample_at(dem_layer, point)


def _sample_at(dem_layer, point):
    """Cell value at ``point`` (already in the DEM's CRS), or None for NoData."""
    value, ok = dem_layer.dataProvider().sample(point, 1)
    return float(value) if ok and math.isfinite(value) else None


def read_outcrops(
    layer, features, target_crs, fields, convention, elevation_of=None, transform=None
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
    if transform is None:  # a caller that reads feature by feature passes one for all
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

            text = _text(feat[fields["elevation"]]).strip() if fields.get("elevation") else ""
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


# ---------------------------------------------------------------------------
# Files read without adding a layer to the project
# ---------------------------------------------------------------------------
TEXT_SUFFIXES = (".csv", ".txt", ".tsv")
X_NAMES = ("x", "lon", "lng", "longitude", "easting", "経度", "東距")
Y_NAMES = ("y", "lat", "latitude", "northing", "緯度", "北距")
GEOGRAPHIC_NAMES = ("lon", "lng", "longitude", "lat", "latitude", "経度", "緯度")


def guess_xy(field_names):
    """``(x_field, y_field, geographic)``; ``geographic`` when the names say lon/lat."""
    lower = {name.lower(): name for name in field_names}
    x = next((lower[c] for c in X_NAMES if c in lower), None)
    y = next((lower[c] for c in Y_NAMES if c in lower), None)
    geographic = bool(x and x.lower() in GEOGRAPHIC_NAMES)
    return x, y, geographic


def _header_names(text):
    """Column names of the first line; a quoted name may contain the delimiter."""
    import csv

    if not text.strip():
        return []
    first = text.splitlines()[0]
    return [n.strip() for n in next(csv.reader([first], delimiter=_delimiter(text)))]


def sniff_point_file(path):
    """``(x_field, y_field, geographic)`` guessed from a text file's header; None for other formats."""
    if not path.lower().endswith(TEXT_SUFFIXES):
        return None
    with open(path, "rb") as handle:
        text, _ = decode_text(handle.read(65536))
    return guess_xy(_header_names(text))


def decode_text(raw):
    """``(text, encoding)``: UTF-8 (with or without BOM) first, then CP932 (Shift_JIS)."""
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("文字コードを判別できません（UTF-8 か Shift_JIS で保存してください）。")


def _delimiter(text):
    head = text.splitlines()[0] if text else ""
    return max((",", "\t", ";"), key=head.count)


class PointFile:
    """A point file opened as a layer that is not in the project.

    Use as a context manager: the temporary UTF-8 copy of a text file is removed on exit.
    ``layer`` is a ``QgsVectorLayer``; ``encoding`` is what the text file was decoded as.
    """

    def __init__(self, path, crs=None, x_field=None, y_field=None):
        self.path = path
        self.encoding = None
        self._folder = None
        self.layer = self._open(path, crs, x_field, y_field)

    def _open(self, path, crs, x_field, y_field):
        import os

        from qgis.core import QgsVectorLayer

        if not os.path.isfile(path):
            raise ValueError(f"ファイルがありません: {path}")
        if not path.lower().endswith(TEXT_SUFFIXES):
            layer = QgsVectorLayer(path, os.path.basename(path), "ogr")
        else:
            layer = QgsVectorLayer(self._text_uri(path, crs, x_field, y_field), "csv", "delimitedtext")
        if not layer.isValid():
            raise ValueError(f"点ファイルとして開けません: {os.path.basename(path)}")
        return layer

    def _text_uri(self, path, crs, x_field, y_field):
        import os
        import tempfile

        from qgis.core import QgsCoordinateReferenceSystem
        from qgis.PyQt.QtCore import QUrl

        if not (crs and QgsCoordinateReferenceSystem(crs).isValid()):
            raise ValueError("点ファイルの座標系を指定してください（例: EPSG:6676、緯度経度なら EPSG:4326）。")
        with open(path, "rb") as handle:
            text, self.encoding = decode_text(handle.read())
        self._folder = tempfile.mkdtemp(prefix="geol_csv_")
        copy = os.path.join(self._folder, "points.csv")  # plain UTF-8, ASCII path
        with open(copy, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        names = _header_names(text)
        guessed_x, guessed_y, _ = guess_xy(names)
        x_field, y_field = x_field or guessed_x, y_field or guessed_y
        if not (x_field and y_field):
            raise ValueError(f"X・Y の列を決められません。列: {names}")
        query = {
            "type": "csv",
            "delimiter": _delimiter(text),
            "xField": x_field,
            "yField": y_field,
            "detectTypes": "no",  # keep labels like "A" and "1" as written
            "crs": crs,
        }
        # The provider wants delimiter and crs as written; only field names are encoded.
        for key in ("xField", "yField"):
            query[key] = QUrl.toPercentEncoding(query[key]).data().decode("ascii")
        query["delimiter"] = "%09" if query["delimiter"] == "\t" else query["delimiter"]
        encoded = query
        return QUrl.fromLocalFile(copy).toString() + "?" + "&".join(f"{k}={v}" for k, v in encoded.items())

    def close(self):
        import shutil

        self.layer = None
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def shift_to_table_basis(outcrops, declination_west):
    """True-north strikes (GeoTrail) as the table stores them: measured, before correction.

    The table holds measured strikes and the run subtracts the western declination, so a
    true-north strike ``s`` is stored as ``s + declination_west``. Returns new tuples.
    """
    if not declination_west:
        return list(outcrops)
    shifted = []
    for row in outcrops:
        strike = row[3]
        if strike is not None:
            strike = (strike + declination_west) % 360.0
        shifted.append((*row[:3], strike, *row[4:]))
    return shifted


def locate_on_dem(dem_layer, x, y, crs):
    """``(status, z)``: ``"ok"`` with the cell value, ``"outside"`` the DEM, or ``"nodata"``."""
    point = QgsCoordinateTransform(crs, dem_layer.crs(), QgsProject.instance()).transform(QgsPointXY(x, y))
    if not dem_layer.extent().contains(point):
        return "outside", None
    z = _sample_at(dem_layer, point)
    return ("ok", z) if z is not None else ("nodata", None)
