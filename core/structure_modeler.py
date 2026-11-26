# -*- coding: utf-8 -*-
"""Geological structure modeling: planar (monoclinal) and curved (folded) strata.

Strike and Dip Convention (Right-Hand Rule, RHR):
    - Strike (0-360 deg): Clockwise azimuth from North (+Y) along the horizontal
      line on the bedding plane such that the plane dips downward to the right
      (dip direction = strike + 90 deg clockwise).
    - Dip (0-90 deg): Angle of steepest descent below the horizontal plane.
"""

import math
import os
import tempfile

import numpy as np
import processing
from osgeo import gdal
from scipy.interpolate import Rbf
from qgis.core import (
    Qgis,
    QgsLineSymbol,
    QgsProject,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)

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


def create_planar_stratum_raster(
    dem_path,
    output_path,
    x0,
    y0,
    z0,
    strike_deg,
    dip_deg,
):
    """Generate a planar stratum elevation raster Z_stratum matching the input DEM grid.

    Uses the plane equation:
        z(x, y) = z0 - (nx * (x - x0) + ny * (y - y0)) / nz

    Args:
        dem_path (str): Path to reference projected DEM GeoTIFF.
        output_path (str): Output GeoTIFF path for Z_stratum.
        x0 (float): Reference outcrop X coordinate (map units).
        y0 (float): Reference outcrop Y coordinate (map units).
        z0 (float): Reference outcrop elevation Z (meters).
        strike_deg (float): RHR strike azimuth [0, 360] degrees.
        dip_deg (float): Dip angle [0, 90) degrees.

    Returns:
        str: Path to the generated stratum elevation GeoTIFF.
    """
    nx, ny, nz = strike_dip_to_normal(strike_deg, dip_deg)
    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)

    z_stratum = z0 - (nx * (x_grid - x0) + ny * (y_grid - y0)) / nz

    out_nodata = nodata if nodata is not None else -9999.0
    if nodata is not None:
        mask = np.isnan(terrain) if np.isnan(nodata) else (terrain == nodata)
        z_stratum = np.where(mask, out_nodata, z_stratum)

    _write_float_geotiff(output_path, z_stratum, gt, proj, nodata=out_nodata)
    log_info(
        f"Created planar stratum raster (strike={strike_deg}, dip={dip_deg}) at {output_path}"
    )
    return output_path


def create_curved_stratum_raster(
    dem_path,
    output_path,
    control_points,
    rbf_function="thin_plate",
):
    """Generate a curved (folded) stratum elevation raster via scipy.interpolate.Rbf.

    Args:
        dem_path (str): Path to reference projected DEM GeoTIFF.
        output_path (str): Output GeoTIFF path for Z_stratum.
        control_points (list[tuple[float, float, float]]): List of (x, y, z) points (>= 3).
        rbf_function (str): Radial basis function name (default 'thin_plate').

    Returns:
        str: Path to the generated stratum elevation GeoTIFF.
    """
    if len(control_points) < 3:
        raise ValueError(
            f"At least 3 control points are required for RBF interpolation, got {len(control_points)}"
        )

    pts = np.asarray(control_points, dtype=np.float64)
    xs, ys, zs = pts[:, 0], pts[:, 1], pts[:, 2]

    terrain, nodata, gt, proj, x_grid, y_grid = _read_dem_grid(dem_path)
    rbf = Rbf(xs, ys, zs, function=rbf_function)
    z_stratum = rbf(x_grid, y_grid)

    out_nodata = nodata if nodata is not None else -9999.0
    if nodata is not None:
        mask = np.isnan(terrain) if np.isnan(nodata) else (terrain == nodata)
        z_stratum = np.where(mask, out_nodata, z_stratum)

    _write_float_geotiff(output_path, z_stratum, gt, proj, nodata=out_nodata)
    log_info(
        f"Created curved stratum raster ({len(control_points)} pts, rbf={rbf_function}) at {output_path}"
    )
    return output_path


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

    delta_z_path = os.path.join(work_dir, f"{model_name}_delta_z.tif")
    stratum_contours_path = os.path.join(work_dir, f"{model_name}_stratum_contours.gpkg")
    boundary_path = os.path.join(work_dir, f"{model_name}_boundary.gpkg")

    compute_delta_z_raster(dem_path, stratum_path, delta_z_path)

    try:
        sc_res = processing.run(
            "gdal:contour",
            {
                "INPUT": stratum_path,
                "BAND": 1,
                "INTERVAL": float(contour_interval),
                "FIELD_NAME": "STRAT_ELEV",
                "CREATE_3D": False,
                "IGNORE_NODATA": True,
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
                "INPUT": delta_z_path,
                "BAND": 1,
                "INTERVAL": 1000000.0,
                "FIELD_NAME": "DELTA_Z",
                "CREATE_3D": False,
                "IGNORE_NODATA": True,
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

    sc_layer = QgsVectorLayer(sc_res["OUTPUT"], f"地層等高線_{model_name}", "ogr")
    bd_layer = QgsVectorLayer(bd_res["OUTPUT"], f"地質境界線_{model_name}", "ogr")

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
        "delta_z_path": delta_z_path,
        "stratum_contours_path": sc_res["OUTPUT"],
        "boundary_path": bd_res["OUTPUT"],
        "stratum_contours_layer": sc_layer,
        "boundary_layer": bd_layer,
    }


def register_hypothesis_group(
    group_name,
    stratum_contours_layer,
    boundary_layer,
    project=None,
):
    """Create an independent QgsLayerTreeGroup for a structural hypothesis."""
    proj = project or QgsProject.instance()
    root = proj.layerTreeRoot()

    existing = root.findGroup(group_name)
    if existing is not None:
        root.removeChildNode(existing)

    grp = root.addGroup(group_name)
    if boundary_layer is not None and boundary_layer.isValid():
        proj.addMapLayer(boundary_layer, False)
        grp.addLayer(boundary_layer)
    if stratum_contours_layer is not None and stratum_contours_layer.isValid():
        proj.addMapLayer(stratum_contours_layer, False)
        grp.addLayer(stratum_contours_layer)

    return grp
