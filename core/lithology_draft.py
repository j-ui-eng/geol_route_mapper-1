# -*- coding: utf-8 -*-
"""Priority-stacked lithology draft polygon and cut-boundary generator."""

import json
import os
import tempfile
import time

import numpy as np
from osgeo import gdal, ogr, osr
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsPointXY,
    QgsProject,
    QgsRendererCategory,
    QgsRuleBasedRenderer,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant

from .persistence import outputs_dir, persist_layers


DEFAULT_BASE_UNIT = {"unit_name": "Basement", "fill_color": "#D3D3D3"}
SIDE_ABOVE = "above"  # terrain >= stratum (DeltaZ >= 0)
SIDE_BELOW = "below"  # terrain < stratum (DeltaZ < 0)


def lithology_stack_path(fallback_root, project=None):
    """Path to ``<project>_geol/lithology_stack.json``."""
    return os.path.join(outputs_dir(fallback_root, project), "lithology_stack.json")


def save_lithology_stack(path, data):
    """Persist the priority stack configuration to JSON (UTF-8, LF)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "schema_version": 1,
        "base_unit": data.get("base_unit") or dict(DEFAULT_BASE_UNIT),
        "stack": list(data.get("stack") or []),
        "min_polygon_area_m2": float(data.get("min_polygon_area_m2", 100.0)),
        "extrapolation_distance_m": float(data.get("extrapolation_distance_m", 0.0)),
        "smooth": bool(data.get("smooth", False)),
    }
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def load_lithology_stack(path):
    """Load a saved priority stack JSON, returning defaults if missing."""
    if not path or not os.path.exists(path):
        return {
            "schema_version": 1,
            "base_unit": dict(DEFAULT_BASE_UNIT),
            "stack": [],
            "min_polygon_area_m2": 100.0,
            "extrapolation_distance_m": 0.0,
            "smooth": False,
        }
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {
        "schema_version": int(data.get("schema_version", 1)),
        "base_unit": data.get("base_unit") or dict(DEFAULT_BASE_UNIT),
        "stack": list(data.get("stack") or []),
        "min_polygon_area_m2": float(data.get("min_polygon_area_m2", 100.0)),
        "extrapolation_distance_m": float(data.get("extrapolation_distance_m", 0.0)),
        "smooth": bool(data.get("smooth", False)),
    }


def _read_aligned_array(raster_path, ref_ds):
    """Read band 1 of ``raster_path`` aligned to ``ref_ds`` grid as float64 with NaN."""
    src = gdal.Open(raster_path, gdal.GA_ReadOnly)
    if src is None:
        raise RuntimeError(f"ラスタを開けません: {raster_path}")
    same_grid = (
        src.RasterXSize == ref_ds.RasterXSize
        and src.RasterYSize == ref_ds.RasterYSize
        and src.GetGeoTransform() == ref_ds.GetGeoTransform()
    )
    if not same_grid:
        gt = ref_ds.GetGeoTransform()
        bounds = (
            gt[0],
            gt[3] + gt[5] * ref_ds.RasterYSize,
            gt[0] + gt[1] * ref_ds.RasterXSize,
            gt[3],
        )
        warped = gdal.Warp(
            "",
            src,
            format="MEM",
            width=ref_ds.RasterXSize,
            height=ref_ds.RasterYSize,
            outputBounds=bounds,
            dstSRS=ref_ds.GetProjection(),
            resampleAlg=gdal.GRA_Bilinear,
        )
        src = None
        if warped is None:
            raise RuntimeError(f"ラスタを基準グリッドに揃えられません: {raster_path}")
        ds = warped
    else:
        ds = src
    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    arr = band.ReadAsArray().astype(np.float64)
    ds = None
    if nodata is not None and np.isfinite(nodata):
        arr[arr == nodata] = np.nan
    arr[~np.isfinite(arr)] = np.nan
    return arr


def _classify_grid(stack_entries):
    """Compute priority-ordered class IDs (1..N for stack, N+1 for base, 0 for NoData)."""
    if not stack_entries:
        raise ValueError("優先度スタックに 1 つ以上の試行を追加してください。")
    ref_dem = stack_entries[0]["dem_path"]
    ref_ds = gdal.Open(ref_dem, gdal.GA_ReadOnly)
    if ref_ds is None:
        raise RuntimeError(f"DEM を開けません: {ref_dem}")
    try:
        dem_arr = _read_aligned_array(ref_dem, ref_ds)
        valid_dem = np.isfinite(dem_arr)
        base_id = len(stack_entries) + 1
        class_id = np.where(valid_dem, base_id, 0).astype(np.int32)

        for idx, entry in enumerate(stack_entries, start=1):
            stratum_arr = _read_aligned_array(entry["stratum_path"], ref_ds)
            side = entry.get("side", SIDE_ABOVE)
            cond = (dem_arr >= stratum_arr) if side == SIDE_ABOVE else (dem_arr < stratum_arr)
            assign = (class_id == base_id) & np.isfinite(stratum_arr) & cond
            class_id[assign] = idx

        gt = ref_ds.GetGeoTransform()
        proj = ref_ds.GetProjection()
        return class_id, gt, proj
    finally:
        ref_ds = None


def _polygonize_classes(class_id, gt, proj, work_dir):
    """Polygonize integer ``class_id`` array into a temporary GeoPackage layer."""
    rows, cols = class_id.shape
    tif_path = os.path.join(work_dir, "lith_classes.tif")
    mem_drv = gdal.GetDriverByName("GTiff")
    ras = mem_drv.Create(tif_path, cols, rows, 1, gdal.GDT_Int32)
    ras.SetGeoTransform(gt)
    ras.SetProjection(proj)
    band = ras.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.WriteArray(class_id)
    band.FlushCache()

    poly_path = os.path.join(work_dir, "lith_raw_poly.gpkg")
    ogr_drv = ogr.GetDriverByName("GPKG")
    if os.path.exists(poly_path):
        ogr_drv.DeleteDataSource(poly_path)
    vec_ds = ogr_drv.CreateDataSource(poly_path)
    srs = osr.SpatialReference()
    if proj:
        srs.ImportFromWkt(proj)
    ogr_lyr = vec_ds.CreateLayer("lith", srs=srs, geom_type=ogr.wkbPolygon)
    ogr_lyr.CreateField(ogr.FieldDefn("class_id", ogr.OFTInteger))
    gdal.Polygonize(band, band, ogr_lyr, 0)
    vec_ds = None
    ras = None
    return poly_path, QgsCoordinateReferenceSystem.fromWkt(proj)


def _style_polygons(layer, unit_colors):
    categories = []
    for unit_name, hex_color in unit_colors.items():
        color = QColor(hex_color)
        if not color.isValid():
            color = QColor("#CCCCCC")
        color.setAlpha(160)
        symbol = QgsFillSymbol.createSimple(
            {
                "color": f"{color.red()},{color.green()},{color.blue()},{color.alpha()}",
                "outline_color": "#424242",
                "outline_width": "0.25",
            }
        )
        categories.append(QgsRendererCategory(unit_name, symbol, unit_name))
    layer.setRenderer(QgsCategorizedSymbolRenderer("unit_name", categories))


def _style_boundaries(layer):
    root = QgsRuleBasedRenderer.Rule(None)
    for label, expr, style, width in (
        ("確実（露頭近傍）", '"line_certainty" = \'solid\'', "solid", "0.75"),
        ("推定（外挿）", '"line_certainty" = \'dashed\'', "dash", "0.5"),
    ):
        sym = QgsLineSymbol.createSimple({"color": "#212121", "width": width, "line_style": style})
        rule = QgsRuleBasedRenderer.Rule(sym)
        rule.setFilterExpression(expr)
        rule.setLabel(label)
        root.appendChild(rule)
    layer.setRenderer(QgsRuleBasedRenderer(root))


def generate_lithology_draft(
    stack_entries,
    base_unit=None,
    output_dir=None,
    min_polygon_area_m2=100.0,
    extrapolation_distance_m=0.0,
    smooth=False,
    generate_polygons=True,
    generate_boundaries=True,
):
    """Generate cut-and-cross-cut lithology draft polygons and boundary lines.

    Returns:
        dict: Keys ``'polygons_layer'``, ``'boundaries_layer'`` (None if disabled),
        and ``'gpkg_path'``.
    """
    base = base_unit or dict(DEFAULT_BASE_UNIT)
    work_dir = tempfile.mkdtemp(prefix="geol_lith_")
    class_id, gt, proj = _classify_grid(stack_entries)
    raw_poly_path, crs = _polygonize_classes(class_id, gt, proj, work_dir)

    raw_layer = QgsVectorLayer(raw_poly_path, "raw", "ogr")
    id_to_meta = {
        idx: {
            "unit_name": entry.get("unit_name") or f"Unit_{idx}",
            "fill_color": entry.get("fill_color") or "#AECBFA",
            "priority": idx,
        }
        for idx, entry in enumerate(stack_entries, start=1)
    }
    id_to_meta[len(stack_entries) + 1] = {
        "unit_name": base.get("unit_name") or "Basement",
        "fill_color": base.get("fill_color") or "#D3D3D3",
        "priority": len(stack_entries) + 1,
    }

    poly_layer = QgsVectorLayer("MultiPolygon", "Lithology_Polygons", "memory")
    poly_layer.setCrs(crs)
    poly_layer.dataProvider().addAttributes(
        [
            QgsField("unit_name", QVariant.String),
            QgsField("fill_color", QVariant.String),
            QgsField("priority", QVariant.Int),
        ]
    )
    poly_layer.updateFields()

    unit_colors = {}
    poly_features = []
    for feat in raw_layer.getFeatures():
        cid = int(feat["class_id"])
        meta = id_to_meta.get(cid)
        if meta is None:
            continue
        geom = feat.geometry()
        if geom.isEmpty() or (min_polygon_area_m2 > 0 and geom.area() < min_polygon_area_m2):
            continue
        if smooth:
            geom = geom.smooth(1, 0.25)
        geom.convertToMultiType()
        out_feat = QgsFeature(poly_layer.fields())
        out_feat.setGeometry(geom)
        out_feat.setAttributes([meta["unit_name"], meta["fill_color"], meta["priority"]])
        poly_features.append(out_feat)
        unit_colors[meta["unit_name"]] = meta["fill_color"]

    poly_layer.dataProvider().addFeatures(poly_features)
    poly_layer.updateExtents()
    _style_polygons(poly_layer, unit_colors)

    line_layer = QgsVectorLayer("MultiLineString", "Lithology_Boundaries", "memory")
    line_layer.setCrs(crs)
    line_layer.dataProvider().addAttributes(
        [
            QgsField("unit_name", QVariant.String),
            QgsField("line_certainty", QVariant.String),
        ]
    )
    line_layer.updateFields()

    outcrop_pts = []
    for entry in stack_entries:
        for pt in entry.get("outcrop_points") or ():
            outcrop_pts.append(pt[:2])
    reach = (
        QgsGeometry.unaryUnion(
            [
                QgsGeometry.fromPointXY(QgsPointXY(x, y)).buffer(extrapolation_distance_m, 24)
                for x, y in outcrop_pts
            ]
        )
        if extrapolation_distance_m > 0 and outcrop_pts
        else None
    )

    line_features = []
    for feat in poly_features:
        bgeom = feat.geometry().convertToType(QgsWkbTypes.LineGeometry, True)
        if bgeom.isEmpty():
            continue
        parts = (
            [("solid", bgeom.intersection(reach)), ("dashed", bgeom.difference(reach))]
            if reach is not None
            else [("solid", bgeom)]
        )
        for certainty, part in parts:
            if part.isEmpty() or part.type() != QgsWkbTypes.LineGeometry:
                continue
            part.convertToMultiType()
            lf = QgsFeature(line_layer.fields())
            lf.setGeometry(part)
            lf.setAttributes([feat["unit_name"], certainty])
            line_features.append(lf)

    line_layer.dataProvider().addFeatures(line_features)
    line_layer.updateExtents()
    _style_boundaries(line_layer)

    to_save = []
    if generate_polygons:
        to_save.append(poly_layer)
    if generate_boundaries:
        to_save.append(line_layer)

    out_folder = output_dir or work_dir
    stamp = time.strftime("%Y%m%d_%H%M%S")
    saved = persist_layers(to_save, out_folder, f"lithology_draft_{stamp}") if to_save else []
    by_name = {lyr.name(): lyr for lyr in saved}
    return {
        "polygons_layer": by_name.get("Lithology_Polygons"),
        "boundaries_layer": by_name.get("Lithology_Boundaries"),
        "gpkg_path": saved[0].source().split("|")[0] if saved else None,
    }
