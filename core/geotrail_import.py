# -*- coding: utf-8 -*-
"""Read GeoTrail structure points (GeoTrail ``docs/exchange-format.md``, version 1).

``rhr_strike`` is a true-north right-hand-rule azimuth, so magnetic declination
must not be applied again. Grid convergence still has to be.
"""

import os
import tempfile
import zipfile

from qgis.core import QgsProject, QgsVectorLayer

from .attitude import CONVENTION_RHR
from .outcrop_import import _text, normalize_role, read_outcrops

SUPPORTED_MAJOR = "1"
BEDDING = "層理面"
# Without these the selection rules cannot be applied.
ESSENTIAL_COLUMNS = ("rhr_strike", "dip", "measurement_kind", "structure_type", "dip_direction")
REQUIRED_COLUMNS = ESSENTIAL_COLUMNS + (
    "schema_version",
    "outcrop_id",
    "structure_index",
    "strike",
    "true_strike",
    "dip_category",
    "way_up",
)


def is_geotrail(field_names):
    """True for a GeoTrail structure layer, including exports without a version."""
    return {"rhr_strike", "true_strike", "dip"} <= set(field_names)


def check_schema(field_names, versions):
    """``(error, warnings)``. ``error`` is None when the layer can be read.

    Args:
        field_names: Attribute names of the layer.
        versions: ``schema_version`` values of the features to be read.
    """
    names = set(field_names)
    missing = [c for c in ESSENTIAL_COLUMNS if c not in names]
    if missing:
        return f"GeoTrail の必須列がありません: {', '.join(missing)}", []
    warnings = []
    found = {str(v) for v in versions if _text(v)}
    unsupported = sorted(v for v in found if v.split(".")[0] != SUPPORTED_MAJOR)
    if unsupported:
        warnings.append(f"未対応の仕様の版です: {', '.join(unsupported)}")
    if not found:
        warnings.append("仕様の版がない古い出力です。未入力の値が 0 になっている場合があります。")
    absent = [c for c in REQUIRED_COLUMNS if c not in names and c != "schema_version"]
    if absent:
        warnings.append(f"列がありません: {', '.join(absent)}")
    return None, warnings


def exclusion_reason(feature):
    """Why this record is not a usable bedding attitude, or None."""
    if _text(feature["measurement_kind"]) != "PLANAR":
        return "面構造ではありません"
    if _text(feature["structure_type"]) != BEDDING:
        return "層理面ではありません"
    try:
        dip = float(_text(feature["dip"]))
    except ValueError:
        return "傾斜が未入力です"
    if dip <= 0.5:
        return None
    if dip >= 89.5:
        return "垂直層です"
    if not _text(feature["dip_direction"]).strip():
        return "傾斜方向がありません"
    if not _text(feature["rhr_strike"]):
        return "右手則の走向がありません"
    return None


class _Record:
    """A feature seen through the columns the shared reader expects."""

    def __init__(self, feature):
        self._feature = feature

    def id(self):
        return self._feature.id()

    def geometry(self):
        return self._feature.geometry()

    def __getitem__(self, name):
        value = self._feature[name]
        # A horizontal bed has no meaningful strike, so a missing one is fine.
        if name == "rhr_strike" and not _text(value):
            return 0.0
        return value


def _geotrail_metadata(feature, names):
    """Extract optional v2 table metadata from a GeoTrail feature."""
    role_val = _text(feature["role"]) if "role" in names else ""
    raw_lith = ""
    for col in ("raw_lithology", "rock_name"):
        if col in names and _text(feature[col]).strip():
            raw_lith = _text(feature[col]).strip()
            break
    unit_lbl = ""
    for col in ("unit_label", "formation_name", "unit_id"):
        if col in names and _text(feature[col]).strip():
            unit_lbl = _text(feature[col]).strip()
            break
    return {
        "role": normalize_role(role_val) if role_val else "boundary",
        "raw_lithology": raw_lith,
        "unit_label": unit_lbl,
    }


def read_geotrail_outcrops(
    layer, features, target_crs, elevation_of, include_metadata=False
):
    """Bedding attitudes of a GeoTrail layer. Elevations come from the DEM.

    Returns:
        tuple[list, list[str], int]: Outcrops, one message per excluded feature,
        and the number of overturned beds among the outcrops.
    """
    usable, skipped, overturned = [], [], 0
    names = {field.name() for field in layer.fields()}
    for feature in sorted(features, key=lambda f: f.id()):
        reason = exclusion_reason(feature)
        if reason:
            skipped.append(f"地物 {feature.id()}: {reason}")
        else:
            usable.append(feature)
    fields = {"elevation": None, "strike": "rhr_strike", "dip": "dip"}
    outcrops = []
    for feature in usable:
        rows, failed = read_outcrops(
            layer, [_Record(feature)], target_crs, fields, CONVENTION_RHR, elevation_of
        )
        if include_metadata and rows:
            meta = _geotrail_metadata(feature, names)
            rows = [(*row, meta) for row in rows]
        outcrops += rows
        skipped += failed
        if rows and "way_up" in names and _text(feature["way_up"]) == "OVERTURNED":
            overturned += 1
    return outcrops, skipped, overturned


_LAYER_ORDER = (
    ("_03_structures.geojson", 0),
    ("_04_samples.geojson", 1),
    ("_02_outcrops.geojson", 2),
    ("_02b_floats.geojson", 3),
    ("_01_routes.geojson", 4),
)


def _geotrail_layer_sort_key(path):
    name = os.path.basename(path).lower()
    for suffix, order in _LAYER_ORDER:
        if name.endswith(suffix):
            return (order, name)
    return (99, name)


def _safe_extract_zip(zip_path, target_dir):
    abs_target = os.path.abspath(target_dir)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            dest = os.path.abspath(os.path.join(abs_target, member.filename))
            if os.path.commonpath([abs_target, dest]) != abs_target:
                raise ValueError(f"不正な ZIP パスが含まれています: {member.filename}")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(member, "r") as src, open(dest, "wb") as dst:
                dst.write(src.read())


def _collect_geojson_files(root_dir):
    found = []
    for dirpath, _, filenames in os.walk(root_dir):
        for fname in filenames:
            if fname.lower().endswith(".geojson"):
                found.append(os.path.join(dirpath, fname))
    return sorted(found, key=_geotrail_layer_sort_key)


def _infer_package_group_name(source_path, layers):
    for lyr in layers:
        names = {f.name() for f in lyr.fields()}
        if "project_name" in names:
            for feat in lyr.getFeatures():
                pname = _text(feat["project_name"]).strip()
                if pname:
                    return f"GeoTrail_{pname}"
    stem = os.path.splitext(os.path.basename(os.path.normpath(source_path)))[0]
    return f"GeoTrail_{stem}" if stem else "GeoTrail_Import"


def import_geotrail_package(path, project=None, group_name=None, extract_dir=None):
    """Load all GeoTrail GeoJSON layers from a ZIP or folder into one QGIS layer group."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"ファイルまたはフォルダが見つかりません: {path}")

    if os.path.isfile(path) and path.lower().endswith(".zip"):
        stem = os.path.splitext(os.path.basename(path))[0] or "geotrail"
        target_dir = extract_dir or tempfile.mkdtemp(prefix=f"{stem}_")
        os.makedirs(target_dir, exist_ok=True)
        _safe_extract_zip(path, target_dir)
        scan_dir = target_dir
    elif os.path.isdir(path):
        scan_dir = path
    else:
        raise ValueError(f"GeoTrail の ZIP またはフォルダを指定してください: {path}")

    geojson_paths = _collect_geojson_files(scan_dir)
    if not geojson_paths:
        raise ValueError("GeoJSON ファイルが見つかりません。")

    layers = []
    structures_layer = None
    for gpath in geojson_paths:
        layer_name = os.path.splitext(os.path.basename(gpath))[0]
        layer = QgsVectorLayer(gpath, layer_name, "ogr")
        if not layer.isValid():
            continue
        qml_path = os.path.splitext(gpath)[0] + ".qml"
        if os.path.isfile(qml_path):
            layer.loadNamedStyle(qml_path)
        layers.append(layer)
        if structures_layer is None and os.path.basename(gpath).lower().endswith("_03_structures.geojson"):
            structures_layer = layer

    if not layers:
        raise ValueError("有効な GeoJSON レイヤを読み込めませんでした。")

    proj = project or QgsProject.instance()
    resolved_group = group_name or _infer_package_group_name(path, layers)
    root = proj.layerTreeRoot()
    existing = root.findGroup(resolved_group)
    if existing is not None:
        root.removeChildNode(existing)
    group = root.insertGroup(0, resolved_group)

    for layer in layers:
        proj.addMapLayer(layer, False)
        group.addLayer(layer)

    return {
        "group_name": resolved_group,
        "group": group,
        "layers": layers,
        "structures_layer": structures_layer,
    }
