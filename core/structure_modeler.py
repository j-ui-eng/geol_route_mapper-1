# -*- coding: utf-8 -*-
"""Geological structure modeling: planar (monoclinal) and curved (folded) strata.

Strike and Dip Convention (Right-Hand Rule, RHR):
    - Strike (0-360 deg): Clockwise azimuth from North (+Y) along the horizontal
      line on the bedding plane such that the plane dips downward to the right
      (dip direction = strike + 90 deg clockwise).
    - Dip (0-90 deg): Angle of steepest descent below the horizontal plane.
"""

import datetime
import json
import math
import os
import re
import tempfile

import numpy as np
import processing
from osgeo import gdal
from scipy.interpolate import Rbf
from qgis.core import (
    Qgis,
    QgsFeature,
    QgsGeometry,
    QgsLineSymbol,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsReferencedRectangle,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)

from .busk import busk_surface
from . import trial_groups
from .interpolation import (
    ALPHA_DEFAULT,
    SIGMA_DEFAULT,
    check_no_duplicates,
    check_not_collinear,
    detrended,
    filter_dip_only_constraints,
    fit_hermite_rbf,
    gradient,
    line_surface,
    outcrops_xy,
    two_point_surface,
)
from .contour_input import with_exact_range
from .persistence import safe_stem
from .utils import log_error, log_info


def strike_dip_to_normal(strike_deg, dip_deg):
    """Convert RHR strike and dip (degrees) to an upward unit normal vector (nx, ny, nz).

    Right-Hand Rule (RHR):
        Looking along the strike azimuth ``strike_deg`` (clockwise from North),
        the stratum dips downward to the right (``dip_dir = strike_deg + 90``).

    Args:
        strike_deg (float): Strike azimuth in degrees [0, 360].
        dip_deg (float): Dip angle in degrees [0, 90).

    Returns:
        tuple[float, float, float]: Unit normal vector (nx, ny, nz) with nz > 0.

    Raises:
        ValueError: If strike or dip is out of valid range (including vertical dip >= 90).
    """
    if not (0.0 <= strike_deg <= 360.0):
        raise ValueError(f"Strike must be within [0, 360] degrees, got {strike_deg}")
    if not (0.0 <= dip_deg < 90.0):
        raise ValueError(
            f"Dip must be within [0, 90) degrees for elevation surface z(x,y), got {dip_deg}"
        )

    dip_dir_rad = math.radians(strike_deg + 90.0)
    dip_rad = math.radians(dip_deg)

    nx = math.sin(dip_dir_rad) * math.sin(dip_rad)
    ny = math.cos(dip_dir_rad) * math.sin(dip_rad)
    nz = math.cos(dip_rad)
    return (nx, ny, nz)


def _read_dem_grid(dem_path):
    """Read DEM metadata and pixel-center coordinate grids (X, Y)."""
    ds = gdal.Open(dem_path, gdal.GA_ReadOnly)
    if ds is None:
        raise RuntimeError(f"Unable to open DEM raster: {dem_path}")

    band = ds.GetRasterBand(1)
    terrain = band.ReadAsArray().astype(np.float64)
    nodata = band.GetNoDataValue()
    gt = ds.GetGeoTransform()
    proj = ds.GetProjection()
    rows, cols = terrain.shape

    col_idx = np.arange(cols, dtype=np.float64) + 0.5
    row_idx = np.arange(rows, dtype=np.float64) + 0.5
    cc, rr = np.meshgrid(col_idx, row_idx)

    x_grid = gt[0] + cc * gt[1] + rr * gt[2]
    y_grid = gt[3] + cc * gt[4] + rr * gt[5]

    ds = None
    return terrain, nodata, gt, proj, x_grid, y_grid


def _write_float_geotiff(output_path, array, gt, proj, nodata=-9999.0):
    """Write a 2D NumPy array as a Float32 GeoTIFF matching reference GeoTransform/CRS."""
    driver = gdal.GetDriverByName("GTiff")
    rows, cols = array.shape
    out_ds = driver.Create(output_path, cols, rows, 1, gdal.GDT_Float32)
    if out_ds is None:
        raise RuntimeError(f"Failed to create output GeoTIFF: {output_path}")
    out_ds.SetGeoTransform(gt)
    if proj:
        out_ds.SetProjection(proj)
    out_band = out_ds.GetRasterBand(1)
    out_band.SetNoDataValue(float(nodata))
    out_band.WriteArray(array.astype(np.float32))
    out_band.FlushCache()
    out_ds = None
    return output_path


def weighted_average_normal(attitudes_with_weights):
    """Compute a unit upward normal from weighted ``(strike_deg, dip_deg, weight)`` entries."""
    sum_x = 0.0
    sum_y = 0.0
    sum_z = 0.0
    for strike_deg, dip_deg, weight in attitudes_with_weights:
        w = float(weight)
        if w < 0.0:
            raise ValueError("重みは 0 以上にしてください。")
        nx, ny, nz = strike_dip_to_normal(float(strike_deg), float(dip_deg))
        sum_x += w * nx
        sum_y += w * ny
        sum_z += w * nz
    norm = math.sqrt(sum_x * sum_x + sum_y * sum_y + sum_z * sum_z)
    if norm <= 1.0e-12 or sum_z / norm <= 1.0e-9:
        raise ValueError("平均法線ベクトルが垂直または不定です。")
    return (sum_x / norm, sum_y / norm, sum_z / norm)


def create_planar_stratum_raster(
    dem_path,
    output_path,
    x0,
    y0,
    z0,
    strike_deg,
    dip_deg,
    dip_only_attitudes=None,
    dip_only_weight=0.5,
    dip_only_max_distance=None,
    use_average_normal=False,
):
    """Generate a planar stratum elevation raster Z_stratum matching the input DEM grid.

    Uses the plane equation:
        z(x, y) = z0 - (nx * (x - x0) + ny * (y - y0)) / nz

    When ``use_average_normal`` is True and ``dip_only_attitudes`` are given,
    combines the primary normal (weight 1.0) with filtered ``dip_only`` normals
    (weight ``dip_only_weight``).
    """
    if use_average_normal and dip_only_attitudes:
        weighted = [(strike_deg, dip_deg, 1.0)]
        for _, _, _, _, w, s_deg, d_deg in filter_dip_only_constraints(
            [(x0, y0)], dip_only_attitudes, dip_only_weight, dip_only_max_distance
        ):
            weighted.append((s_deg, d_deg, w))
        nx, ny, nz = weighted_average_normal(weighted)
    else:
        nx, ny, nz = strike_dip_to_normal(strike_deg, dip_deg)
    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)

    z_stratum = z0 - (nx * (x_grid - x0) + ny * (y_grid - y0)) / nz
    _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, z_stratum)
    log_info(
        f"Created planar stratum raster (strike={strike_deg}, dip={dip_deg}) at {output_path}"
    )
    return output_path


def create_dip_constrained_stratum_raster(
    dem_path,
    output_path,
    outcrop_attitudes,
    power=2.0,
    dip_only_attitudes=None,
    dip_only_weight=0.5,
    dip_only_max_distance=None,
):
    """Generate a curved stratum raster constrained by boundary outcrops and optional dip-only outcrops."""
    if not outcrop_attitudes:
        raise ValueError("At least 1 outcrop attitude (x, y, z, strike, dip) is required.")

    xy_p = outcrops_xy(outcrop_attitudes)
    check_no_duplicates(xy_p)
    filtered_dip_only = filter_dip_only_constraints(
        xy_p, dip_only_attitudes, dip_only_weight, dip_only_max_distance
    )
    all_have_attitude = all(
        len(o) >= 5 and o[3] is not None and o[4] is not None for o in outcrop_attitudes
    )

    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)
    eps = 1e-6
    exp = float(power) / 2.0

    if not filtered_dip_only and all_have_attitude:
        num_acc = np.zeros_like(x_grid, dtype=np.float64)
        den_acc = np.zeros_like(x_grid, dtype=np.float64)
        for x_i, y_i, z_i, strike_deg, dip_deg in outcrop_attitudes:
            nx, ny, nz = strike_dip_to_normal(float(strike_deg), float(dip_deg))
            dx = x_grid - float(x_i)
            dy = y_grid - float(y_i)
            plane_z = float(z_i) - (nx * dx + ny * dy) / nz
            w = 1.0 / np.power(dx * dx + dy * dy + eps, exp)
            num_acc += w * plane_z
            den_acc += w
        z_stratum = num_acc / den_acc
    else:
        # Two-stage separation: IDW gradient field over G, then IDW elevation over P.
        grad_constraints = []
        for o in outcrop_attitudes:
            if len(o) >= 5 and o[3] is not None and o[4] is not None:
                gx, gy = gradient(float(o[3]), float(o[4]))
                grad_constraints.append((float(o[0]), float(o[1]), gx, gy, 1.0))
        for x_j, y_j, gx_j, gy_j, w_j, _, _ in filtered_dip_only:
            grad_constraints.append((x_j, y_j, gx_j, gy_j, w_j))
        if not grad_constraints:
            raise ValueError("勾配制約（走向・傾斜）が 1 点以上必要です。")

        gx_num = np.zeros_like(x_grid, dtype=np.float64)
        gy_num = np.zeros_like(x_grid, dtype=np.float64)
        g_den = np.zeros_like(x_grid, dtype=np.float64)
        for x_j, y_j, gx_j, gy_j, w_j in grad_constraints:
            dx = x_grid - x_j
            dy = y_grid - y_j
            phi = w_j / np.power(dx * dx + dy * dy + eps, exp)
            gx_num += phi * gx_j
            gy_num += phi * gy_j
            g_den += phi
        gx_hat = gx_num / g_den
        gy_hat = gy_num / g_den

        z_num = np.zeros_like(x_grid, dtype=np.float64)
        p_den = np.zeros_like(x_grid, dtype=np.float64)
        for o in outcrop_attitudes:
            x_i, y_i, z_i = float(o[0]), float(o[1]), float(o[2])
            dx = x_grid - x_i
            dy = y_grid - y_i
            phi_p = 1.0 / np.power(dx * dx + dy * dy + eps, exp)
            z_i_pred = z_i + gx_hat * dx + gy_hat * dy
            z_num += phi_p * z_i_pred
            p_den += phi_p
        z_stratum = z_num / p_den

    _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, z_stratum)
    log_info(
        f"Created dip-constrained stratum raster ({len(outcrop_attitudes)} boundary, "
        f"{len(filtered_dip_only)} dip-only) at {output_path}"
    )
    return output_path


def create_curved_stratum_raster(
    dem_path,
    output_path,
    control_points,
    rbf_function="thin_plate",
    outcrop_attitudes=None,
):
    """Generate a curved (folded) stratum elevation raster.

    If ``outcrop_attitudes`` (x, y, z, strike_deg, dip_deg) are provided, uses
    dip-constrained weighted least-squares plane blending; otherwise falls back
    to ``scipy.interpolate.Rbf`` over ``control_points``.

    Args:
        dem_path (str): Path to reference projected DEM GeoTIFF.
        output_path (str): Output GeoTIFF path for Z_stratum.
        control_points (list[tuple[float, float, float]]): List of (x, y, z) points (>= 3 for RBF).
        rbf_function (str): Radial basis function name (default 'thin_plate').
        outcrop_attitudes (list[tuple[float, float, float, float, float]], optional):
            Optional list of (x, y, z, strike_deg, dip_deg) constraints.

    Returns:
        str: Path to the generated stratum elevation GeoTIFF.
    """
    if outcrop_attitudes:
        return create_dip_constrained_stratum_raster(
            dem_path, output_path, outcrop_attitudes
        )

    if len(control_points) < 3:
        raise ValueError(
            f"At least 3 control points are required for RBF interpolation, got {len(control_points)}"
        )

    pts = np.asarray(control_points, dtype=np.float64)
    check_no_duplicates(pts)
    check_not_collinear(pts)

    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)
    surface = detrended(
        pts, lambda x, y, residual: Rbf(x, y, residual, function=rbf_function)
    )
    z_stratum = surface(x_grid, y_grid)
    _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, z_stratum)
    log_info(
        f"Created curved stratum raster ({len(control_points)} pts, rbf={rbf_function}) at {output_path}"
    )
    return output_path


def _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, z_stratum):
    """Mask NoData/NaN pixels and write the stratum GeoTIFF."""
    out_nodata = nodata if nodata is not None and not np.isnan(nodata) else -9999.0
    mask = np.isnan(z_stratum)
    if nodata is not None:
        mask |= np.isnan(terrain) if np.isnan(nodata) else (terrain == nodata)
    if mask.all():
        raise ValueError("計算範囲内に地層面を作成できる画素がありません。")
    z_stratum = np.where(mask, out_nodata, z_stratum)
    return _write_float_geotiff(output_path, z_stratum, gt, proj, nodata=out_nodata)


def _write_surface(dem_path, output_path, surface):
    """Evaluate ``surface(x_grid, y_grid)`` on the DEM grid; NaN becomes NoData."""
    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)
    return _mask_and_write_stratum(
        output_path, terrain, nodata, gt, proj, surface(x_grid, y_grid)
    )


def create_two_point_stratum_raster(
    dem_path, output_path, outcrop_attitudes, alpha=ALPHA_DEFAULT
):
    """Stratum raster blended between exactly two outcrops (see two_point_surface)."""
    return _write_surface(
        dem_path,
        output_path,
        lambda x, y: two_point_surface(x, y, outcrop_attitudes, alpha),
    )


def create_busk_stratum_raster(dem_path, output_path, outcrop_attitudes):
    """Stratum raster made of circular arcs between two outcrops (see busk_surface)."""
    return _write_surface(
        dem_path, output_path, lambda x, y: busk_surface(x, y, outcrop_attitudes)
    )


def create_hermite_rbf_stratum_raster(
    dem_path,
    output_path,
    outcrop_attitudes,
    rbf_sigma=SIGMA_DEFAULT,
    regularization=1.0e-8,
    dip_only_attitudes=None,
    dip_only_weight=0.5,
    dip_only_max_distance=None,
):
    """Stratum raster from the gradient-constrained Gaussian RBF."""
    surface = fit_hermite_rbf(
        outcrop_attitudes,
        rbf_sigma,
        regularization,
        dip_only_attitudes=dip_only_attitudes,
        dip_only_weight=dip_only_weight,
        dip_only_max_distance=dip_only_max_distance,
    )
    return _write_surface(dem_path, output_path, surface)


def create_line_stratum_raster(
    dem_path, output_path, line_xy, z0, strike_deg, dip_deg
):
    """Stratum raster made by shifting a drawn structure contour along dip."""
    return _write_surface(
        dem_path,
        output_path,
        lambda x, y: line_surface(x, y, line_xy, z0, strike_deg, dip_deg),
    )


def clip_dem_to_extent(dem_path, extent, output_path, margin_pixels=2):
    """Cut the DEM to ``(xmin, ymin, xmax, ymax)`` plus a pixel margin."""
    ds = gdal.Open(dem_path, gdal.GA_ReadOnly)
    if ds is None:
        raise RuntimeError(f"Unable to open DEM raster: {dem_path}")
    gt, cols, rows = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    xmin, ymin, xmax, ymax = (float(v) for v in extent)
    col0 = max(int(np.floor((xmin - gt[0]) / gt[1])) - margin_pixels, 0)
    col1 = min(int(np.ceil((xmax - gt[0]) / gt[1])) + margin_pixels, cols)
    row0 = max(int(np.floor((ymax - gt[3]) / gt[5])) - margin_pixels, 0)
    row1 = min(int(np.ceil((ymin - gt[3]) / gt[5])) + margin_pixels, rows)
    overlaps = (
        xmax > gt[0]
        and xmin < gt[0] + cols * gt[1]
        and ymin < gt[3]
        and ymax > gt[3] + rows * gt[5]
    )
    if not overlaps or col1 - col0 < 2 or row1 - row0 < 2:
        raise ValueError("指定した範囲が DEM の外か、小さすぎます。")
    out = gdal.Translate(output_path, ds, srcWin=[col0, row0, col1 - col0, row1 - row0])
    if out is None:
        raise RuntimeError("DEM の切り抜きに失敗しました。")
    out = None
    ds = None
    return output_path


def filter_contours(contours_path, output_dir, name, extent=None, elev_min=None, elev_max=None):
    """Limit stratum contours by elevation and cut them to the rectangle."""
    path = contours_path
    conditions = []
    if elev_min is not None:
        conditions.append(f'"STRAT_ELEV" >= {float(elev_min)}')
    if elev_max is not None:
        conditions.append(f'"STRAT_ELEV" <= {float(elev_max)}')
    if conditions:
        path = processing.run(
            "native:extractbyexpression",
            {
                "INPUT": path,
                "EXPRESSION": " AND ".join(conditions),
                "OUTPUT": os.path.join(output_dir, f"{name}_elev.gpkg"),
            },
        )["OUTPUT"]
    if extent is not None:
        path = _clip_lines(path, extent, os.path.join(output_dir, f"{name}_clip.gpkg"))
    return path


def _clip_lines(path, extent, output_path):
    xmin, ymin, xmax, ymax = (float(v) for v in extent)
    crs = QgsVectorLayer(path, "tmp", "ogr").crs()
    return processing.run(
        "native:extractbyextent",
        {
            "INPUT": path,
            "EXTENT": QgsReferencedRectangle(QgsRectangle(xmin, ymin, xmax, ymax), crs),
            "CLIP": True,
            "OUTPUT": output_path,
        },
    )["OUTPUT"]


def create_intersection_points(dem_path, contours_path, output_dir, interval, name):
    """Points where stratum contours cross terrain contours of the same elevation."""
    terrain_path = processing.run(
        "gdal:contour",
        {
            "INPUT": with_exact_range(dem_path),
            "BAND": 1,
            "INTERVAL": float(interval),
            "FIELD_NAME": "ELEV",
            "OUTPUT": os.path.join(output_dir, f"{name}_terrain_contours.gpkg"),
        },
    )["OUTPUT"]

    terrain = {}
    for feat in QgsVectorLayer(terrain_path, "terrain", "ogr").getFeatures():
        terrain.setdefault(round(float(feat["ELEV"]), 3), []).append(feat.geometry())

    strata = QgsVectorLayer(contours_path, "strata", "ogr")
    layer = QgsVectorLayer(
        "Point?field=ELV:double", f"Contour_Intersections_{name}", "memory"
    )
    layer.setCrs(strata.crs())
    points = []
    for feat in strata.getFeatures():
        level = round(float(feat["STRAT_ELEV"]), 3)
        for other in terrain.get(level, []):
            hit = feat.geometry().intersection(other)
            if hit.isEmpty():
                continue
            for vertex_geom in hit.asGeometryCollection():
                if vertex_geom.type() != strata_point_type():
                    continue
                point = QgsFeature(layer.fields())
                point.setGeometry(
                    QgsGeometry.fromPointXY(QgsPointXY(vertex_geom.asPoint()))
                )
                point["ELV"] = level
                points.append(point)
    layer.dataProvider().addFeatures(points)
    layer.updateExtents()
    return layer


def strata_point_type():
    """Geometry type value of points (works on QGIS 3 and 4)."""
    return QgsGeometry.fromPointXY(QgsPointXY(0, 0)).type()


def compute_delta_z_raster(dem_path, stratum_path, output_delta_path):
    """Compute elevation difference raster DeltaZ = Z_terrain - Z_stratum."""
    terrain, nodata, gt, proj, _, _ = _read_dem_grid(dem_path)
    stratum, s_nodata, _, _, _, _ = _read_dem_grid(stratum_path)

    out_nodata = nodata if nodata is not None else -9999.0
    delta_z = terrain - stratum

    if nodata is not None:
        t_mask = np.isnan(terrain) if np.isnan(nodata) else (terrain == nodata)
        delta_z = np.where(t_mask, out_nodata, delta_z)
    if s_nodata is not None:
        s_mask = np.isnan(stratum) if np.isnan(s_nodata) else (stratum == s_nodata)
        delta_z = np.where(s_mask, out_nodata, delta_z)

    _write_float_geotiff(output_delta_path, delta_z, gt, proj, nodata=out_nodata)
    return output_delta_path


def extract_stratum_contours_and_boundary(
    dem_path,
    stratum_path,
    output_dir=None,
    contour_interval=10.0,
    model_name="hypothesis",
    extent=None,
    elev_min=None,
    elev_max=None,
    load_layers=True,
):
    """Extract stratum structure contours and geological boundary (DeltaZ = 0).

    Args:
        dem_path (str): Path to terrain DEM GeoTIFF.
        stratum_path (str): Path to stratum elevation GeoTIFF.
        output_dir (str, optional): Directory for output files.
        contour_interval (float): Stratum contour interval in meters.
        model_name (str): Name used for layer naming.

    Returns:
        dict: Keys 'delta_z_path', 'stratum_contours_path', 'boundary_path',
              'stratum_contours_layer', 'boundary_layer'.
    """
    work_dir = output_dir or tempfile.mkdtemp(prefix="geol_struct_")
    os.makedirs(work_dir, exist_ok=True)

    model_name = safe_stem(model_name)  # typed by the user or read from a trial file
    delta_z_path = os.path.join(work_dir, f"{model_name}_delta_z.tif")
    stratum_contours_path = os.path.join(work_dir, f"{model_name}_stratum_contours.gpkg")
    boundary_path = os.path.join(work_dir, f"{model_name}_boundary.gpkg")

    compute_delta_z_raster(dem_path, stratum_path, delta_z_path)

    try:
        sc_res = processing.run(
            "gdal:contour",
            {
                "INPUT": with_exact_range(stratum_path),
                "BAND": 1,
                "INTERVAL": float(contour_interval),
                "FIELD_NAME": "STRAT_ELEV",
                "CREATE_3D": False,
                "IGNORE_NODATA": False,
                "NODATA": None,
                "OFFSET": 0.0,
                "EXTRA": "",
                "OPTIONS": "",
                "OUTPUT": stratum_contours_path,
            },
        )

        # Extract only level 0 (DeltaZ = 0) using GDAL -fl 0
        bd_res = processing.run(
            "gdal:contour",
            {
                "INPUT": with_exact_range(delta_z_path),
                "BAND": 1,
                "INTERVAL": 1000000.0,
                "FIELD_NAME": "DELTA_Z",
                "CREATE_3D": False,
                "IGNORE_NODATA": False,
                "NODATA": None,
                "OFFSET": 0.0,
                "EXTRA": "-fl 0",
                "OPTIONS": "",
                "OUTPUT": boundary_path,
            },
        )
    except Exception as exc:
        log_error("Failed to extract stratum contours or boundary", exc)
        raise

    contours_out = filter_contours(
        sc_res["OUTPUT"], work_dir, f"{model_name}_stratum", extent, elev_min, elev_max
    )
    boundary_out = bd_res["OUTPUT"]
    if extent is not None:
        boundary_out = _clip_lines(
            boundary_out, extent, os.path.join(work_dir, f"{model_name}_boundary_clip.gpkg")
        )

    result = {
        "delta_z_path": delta_z_path,
        "stratum_contours_path": contours_out,
        "boundary_path": boundary_out,
    }
    if load_layers:
        return load_stratum_contour_layers(result, model_name)
    return result


def load_stratum_contour_layers(result, model_name="hypothesis"):
    """Load and style stratum contour and boundary vector layers on the main thread."""
    sc_layer = QgsVectorLayer(
        result["stratum_contours_path"], f"Stratum_Contours_{model_name}", "ogr"
    )
    bd_layer = QgsVectorLayer(
        result["boundary_path"], f"Geologic_Boundary_{model_name}", "ogr"
    )

    if sc_layer.isValid():
        sc_sym = QgsLineSymbol.createSimple(
            {"color": "#7B1FA2", "width": "0.35", "line_style": "dash"}
        )
        sc_layer.setRenderer(QgsSingleSymbolRenderer(sc_sym))
        sc_layer.triggerRepaint()

    if bd_layer.isValid():
        bd_sym = QgsLineSymbol.createSimple(
            {"color": "#D32F2F", "width": "0.85", "line_style": "solid"}
        )
        bd_layer.setRenderer(QgsSingleSymbolRenderer(bd_sym))
        bd_layer.triggerRepaint()

    return {
        **result,
        "stratum_contours_layer": sc_layer,
        "boundary_layer": bd_layer,
    }


def register_hypothesis_group(
    group_name,
    stratum_contours_layer,
    boundary_layer,
    project=None,
    extra_layers=(),
    model_name=None,
):
    """Create a layer group for a hypothesis, inside its model group if named."""
    proj = project or QgsProject.instance()
    root = proj.layerTreeRoot()

    existing = root.findGroup(group_name)
    if existing is not None:
        root.removeChildNode(existing)

    parent = trial_groups.model_group(root, model_name) if model_name else root
    grp = parent.addGroup(group_name)
    # Points are drawn above the lines.
    points = [layer for layer in extra_layers if layer.name().startswith("Outcrops_")]
    for layer in points:
        proj.addMapLayer(layer, False)
        grp.addLayer(layer)
    extra_layers = [layer for layer in extra_layers if layer not in points]
    if boundary_layer is not None and boundary_layer.isValid():
        proj.addMapLayer(boundary_layer, False)
        grp.addLayer(boundary_layer)
    if stratum_contours_layer is not None and stratum_contours_layer.isValid():
        proj.addMapLayer(stratum_contours_layer, False)
        grp.addLayer(stratum_contours_layer)
    for layer in extra_layers:
        proj.addMapLayer(layer, False)
        grp.addLayer(layer)

    return grp


def _bilinear_sample(array, nodata, gt, xs, ys):
    """Bilinearly sample a north-up raster array at world coordinates (xs, ys)."""
    rows, cols = array.shape
    c_flt = (xs - gt[0]) / gt[1] - 0.5
    r_flt = (ys - gt[3]) / gt[5] - 0.5

    out = np.full(xs.shape, np.nan, dtype=np.float64)
    for idx in range(len(xs)):
        c = c_flt[idx]
        r = r_flt[idx]
        if c < 0.0 or c > cols - 1 or r < 0.0 or r > rows - 1:
            continue
        c0 = int(math.floor(c))
        r0 = int(math.floor(r))
        c1 = min(c0 + 1, cols - 1)
        r1 = min(r0 + 1, rows - 1)
        dc = c - c0
        dr = r - r0
        vals = np.array(
            [array[r0, c0], array[r0, c1], array[r1, c0], array[r1, c1]],
            dtype=np.float64,
        )
        if nodata is not None:
            if np.isnan(nodata):
                if np.any(np.isnan(vals)):
                    continue
            elif np.any(vals == nodata):
                continue
        out[idx] = (
            vals[0] * (1.0 - dc) * (1.0 - dr)
            + vals[1] * dc * (1.0 - dr)
            + vals[2] * (1.0 - dc) * dr
            + vals[3] * dc * dr
        )
    return out


def extract_cross_section_profile(
    dem_path,
    stratum_path,
    start_xy,
    end_xy,
    num_samples=100,
):
    """Sample terrain and stratum elevation profiles along a 2-point section line.

    Args:
        dem_path (str): Path to terrain DEM GeoTIFF.
        stratum_path (str): Path to stratum elevation GeoTIFF.
        start_xy (tuple[float, float]): Section start (x1, y1) in map units.
        end_xy (tuple[float, float]): Section end (x2, y2) in map units.
        num_samples (int): Number of sample points along the line (default 100).

    Returns:
        dict: Keys ``distances``, ``x``, ``y``, ``z_terrain``, ``z_stratum``,
              ``delta_z``, and ``zero_crossings`` (list of interpolated DeltaZ=0 points).
    """
    if num_samples < 2:
        raise ValueError("num_samples must be at least 2.")

    terrain, t_nodata, gt, _, _, _ = _read_dem_grid(dem_path)
    stratum, s_nodata, s_gt, _, _, _ = _read_dem_grid(stratum_path)

    x1, y1 = float(start_xy[0]), float(start_xy[1])
    x2, y2 = float(end_xy[0]), float(end_xy[1])
    t = np.linspace(0.0, 1.0, int(num_samples))
    xs = x1 + t * (x2 - x1)
    ys = y1 + t * (y2 - y1)
    total_len = math.hypot(x2 - x1, y2 - y1)
    distances = t * total_len

    z_terrain = _bilinear_sample(terrain, t_nodata, gt, xs, ys)
    z_stratum = _bilinear_sample(stratum, s_nodata, s_gt, xs, ys)
    delta_z = z_terrain - z_stratum

    zero_crossings = []
    for i in range(len(delta_z) - 1):
        d0, d1 = delta_z[i], delta_z[i + 1]
        if np.isnan(d0) or np.isnan(d1):
            continue
        if d0 == 0.0:
            zero_crossings.append(
                {
                    "distance": float(distances[i]),
                    "x": float(xs[i]),
                    "y": float(ys[i]),
                    "z_terrain": float(z_terrain[i]),
                    "z_stratum": float(z_stratum[i]),
                }
            )
        elif (d0 < 0.0 < d1) or (d0 > 0.0 > d1):
            frac = -d0 / (d1 - d0)
            zt = float(z_terrain[i] + frac * (z_terrain[i + 1] - z_terrain[i]))
            zs = float(z_stratum[i] + frac * (z_stratum[i + 1] - z_stratum[i]))
            zero_crossings.append(
                {
                    "distance": float(distances[i] + frac * (distances[i + 1] - distances[i])),
                    "x": float(xs[i] + frac * (xs[i + 1] - xs[i])),
                    "y": float(ys[i] + frac * (ys[i + 1] - ys[i])),
                    "z_terrain": zt,
                    "z_stratum": zs,
                }
            )

    return {
        "distances": distances,
        "x": xs,
        "y": ys,
        "z_terrain": z_terrain,
        "z_stratum": z_stratum,
        "delta_z": delta_z,
        "zero_crossings": zero_crossings,
    }


def default_trials_dir():
    """Return the default directory for persisting trial JSON files (geol_trials/)."""
    plugin_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(os.path.dirname(plugin_root), "geol_trials")


def next_trial_index(trials_dir, group_names=()):
    """Return a trial number unused by saved JSON files and by layer groups."""
    names = list(group_names)
    if os.path.isdir(trials_dir):
        names += os.listdir(trials_dir)
    pattern = re.compile(r"^(?:trial_(\d+)\.json$|(?:Trial|試行)_(\d+)_)", re.IGNORECASE)
    numbers = [int(m.group(1) or m.group(2)) for m in map(pattern.match, names) if m]
    return max(numbers, default=0) + 1


TRIAL_SCHEMA_VERSION = 2
DEFAULT_DIP_ONLY_WEIGHT = 0.5


def _normalize_outcrop_entry(entry):
    if not isinstance(entry, dict):
        return entry
    normalized = dict(entry)
    normalized.setdefault("role", "boundary")
    normalized.setdefault("unit_label", "")
    normalized.setdefault("raw_lithology", "")
    return normalized


def normalize_trial_data(trial_data, target_version=None):
    """Return a copy of *trial_data* with v2 optional keys defaulted."""
    payload = dict(trial_data)
    if target_version is not None:
        payload["schema_version"] = int(target_version)
    else:
        payload.setdefault("schema_version", 1)

    if "magnetic_declination_deg" not in payload:
        payload["magnetic_declination_deg"] = float(
            payload.get("declination_west_deg", 0.0) or 0.0
        )
    if "declination_west_deg" not in payload:
        payload["declination_west_deg"] = float(
            payload["magnetic_declination_deg"] or 0.0
        )
    payload.setdefault("dip_only_weight", DEFAULT_DIP_ONLY_WEIGHT)
    payload.setdefault("trial_id", payload.get("group_name", ""))

    outcrops = payload.get("outcrops")
    if isinstance(outcrops, list):
        payload["outcrops"] = [_normalize_outcrop_entry(item) for item in outcrops]
    else:
        payload["outcrops"] = []
    return payload


def save_trial_json(trial_data, trials_dir=None, trial_index=None):
    """Save structural modeling trial parameters to ``trial_NN.json`` (UTF-8 / LF).

    Args:
        trial_data (dict): Trial parameters (model_name, mode, params, etc.).
        trials_dir (str, optional): Target directory (defaults to ``geol_trials/``).
        trial_index (int, optional): Explicit trial number NN; auto-incremented if omitted.

    Returns:
        str: Path to the saved JSON file.
    """
    out_dir = trials_dir or default_trials_dir()
    os.makedirs(out_dir, exist_ok=True)

    if trial_index is None:
        existing_nums = []
        for fname in os.listdir(out_dir):
            m = re.match(r"^trial_(\d+)\.json$", fname)
            if m:
                existing_nums.append(int(m.group(1)))
        trial_index = (max(existing_nums) + 1) if existing_nums else 1

    payload = normalize_trial_data(trial_data, target_version=TRIAL_SCHEMA_VERSION)
    payload.setdefault("trial_index", int(trial_index))
    if not payload.get("trial_id"):
        payload["trial_id"] = f"trial_{int(trial_index):02d}"
    payload.setdefault(
        "created_at", datetime.datetime.now().isoformat(timespec="seconds")
    )

    out_path = os.path.join(out_dir, f"trial_{int(trial_index):02d}.json")
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    log_info(f"Saved trial JSON: {out_path}")
    return out_path


def load_trial_json(json_path):
    """Load structural modeling trial parameters from a ``trial_NN.json`` file."""
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "mode" not in data:
        raise ValueError(f"Invalid trial JSON format: {json_path}")
    return normalize_trial_data(data)


def extract_path_profile(dem_path, stratum_path, vertices, num_samples=200):
    """``extract_cross_section_profile`` along a polyline of two or more vertices.

    Samples are shared between segments by length. ``vertex_distances`` holds
    the distance of each vertex along the line.
    """
    points = [(float(x), float(y)) for x, y in vertices]
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])]
    segments = [(a, b, n) for a, b, n in zip(points, points[1:], lengths) if n > 0]
    total = sum(lengths)
    if not segments:
        raise ValueError("測線の長さが 0 です。")
    keys = ("distances", "x", "y", "z_terrain", "z_stratum", "delta_z")
    parts = {key: [] for key in keys}
    crossings, start, vertex_distances = [], 0.0, [0.0]
    for index, (a, b, length) in enumerate(segments):
        count = max(2, int(round(num_samples * length / total)))
        piece = extract_cross_section_profile(dem_path, stratum_path, a, b, count)
        piece["distances"] = piece["distances"] + start
        # The shared vertex is kept once.
        skip = 1 if index else 0
        for key in keys:
            parts[key].append(piece[key][skip:])
        for crossing in piece["zero_crossings"]:
            moved = dict(crossing, distance=crossing["distance"] + start)
            if not crossings or abs(moved["distance"] - crossings[-1]["distance"]) > 1.0e-6:
                crossings.append(moved)
        start += length
        vertex_distances.append(start)
    result = {key: np.concatenate(value) for key, value in parts.items()}
    result["zero_crossings"] = crossings
    result["vertices"] = [segments[0][0]] + [b for _, b, _ in segments]
    result["vertex_distances"] = vertex_distances
    return result
