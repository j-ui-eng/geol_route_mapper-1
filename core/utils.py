# -*- coding: utf-8 -*-
"""Shared utilities for GeolRouteMapper."""

import collections
import datetime
import os
import re
import tempfile
import traceback
import uuid
import processing
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
)

LOG_TAG = "GeolRouteMapper"
RECENT_MESSAGES = collections.deque(maxlen=50)


def _remember(kind, text):
    time = datetime.datetime.now().strftime("%H:%M:%S")
    RECENT_MESSAGES.append(f"{time} [{kind}] {text}")


def log_info(message):
    """Log an informational message to QgsMessageLog."""
    _remember("info", message)
    QgsMessageLog.logMessage(str(message), tag=LOG_TAG, level=Qgis.Info)


def log_error(message, exc=None):
    """Log an error message (and optional exception) to QgsMessageLog."""
    detail = f"{message}: {exc}" if exc is not None else str(message)
    QgsMessageLog.logMessage(detail, tag=LOG_TAG, level=Qgis.Critical)
    trace = (
        "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        if isinstance(exc, BaseException)
        else ""
    )
    _remember("error", f"{detail}\n{trace}".strip())


def notify_user(iface, title, message, level=Qgis.Warning, duration=8):
    """Push a notification to the QGIS message bar if iface is available."""
    _remember("message", message)
    if iface is not None:
        try:
            iface.messageBar().pushMessage(title, message, level=level, duration=duration)
        except Exception as exc:
            log_error("Failed to push messageBar notification", exc)


def resolve_algorithm_id(candidates):
    """Return the first registered Processing algorithm ID from candidates.

    Supports both QGIS 3.28 (grass7:/qgis:) and QGIS 3.36+/3.44 (grass:/native:).
    """
    registry = QgsApplication.processingRegistry()
    for alg_id in candidates:
        if registry.algorithmById(alg_id) is not None:
            return alg_id
    raise RuntimeError(
        f"None of the required Processing algorithms are available: {candidates}"
    )


def compute_utm_crs(lon, lat):
    """Compute the WGS 84 UTM QgsCoordinateReferenceSystem for a lon/lat point."""
    zone = int((lon + 180.0) / 6.0) + 1
    zone = max(1, min(60, zone))
    epsg = (32600 + zone) if lat >= 0.0 else (32700 + zone)
    return QgsCoordinateReferenceSystem(f"EPSG:{epsg}")


def ensure_projected_dem(dem_layer, output_dir=None, iface=None):
    """Ensure the DEM layer uses a projected (meter-based) CRS.

    If the input DEM is in a geographic CRS (degrees), it is automatically
    reprojected to the local WGS 84 UTM zone using ``gdal:warpreproject``.

    Args:
        dem_layer (QgsRasterLayer): Input DEM raster layer.
        output_dir (str, optional): Directory for reprojected GeoTIFF.
        iface: Optional QgisInterface for user notifications.

    Returns:
        QgsRasterLayer: Projected DEM layer (original or reprojected).
    """
    if dem_layer is None or not dem_layer.isValid():
        raise ValueError("Invalid DEM raster layer.")

    crs = dem_layer.crs()
    if not crs.isGeographic():
        return dem_layer

    center = dem_layer.extent().center()
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    if crs != wgs84:
        xform = QgsCoordinateTransform(crs, wgs84, QgsProject.instance())
        center = xform.transform(center)

    target_crs = compute_utm_crs(center.x(), center.y())
    target_dir = output_dir or tempfile.mkdtemp(prefix="geol_dem_")
    os.makedirs(target_dir, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", dem_layer.name()).strip("_") or "dem"
    reproj_path = os.path.join(
        target_dir, f"{safe_name}_utm_{uuid.uuid4().hex[:6]}.tif"
    )

    log_info(
        f"Input DEM is geographic ({crs.authid()}); reprojecting to {target_crs.authid()}."
    )
    notify_user(
        iface,
        LOG_TAG,
        f"地理座標系DEM ({crs.authid()}) を投影座標系 ({target_crs.authid()}) へ自動変換しました。",
        level=Qgis.Info,
        duration=5,
    )

    result = processing.run(
        "gdal:warpreproject",
        {
            "INPUT": dem_layer.source(),
            "SOURCE_CRS": crs,
            "TARGET_CRS": target_crs,
            "RESAMPLING": 1,  # Bilinear
            "NODATA": None,
            "TARGET_RESOLUTION": None,
            "OPTIONS": "",
            "DATA_TYPE": 0,
            "TARGET_EXTENT": None,
            "TARGET_EXTENT_CRS": None,
            "MULTITHREADING": False,
            "EXTRA": "",
            "OUTPUT": reproj_path,
        },
    )
    out_layer = QgsRasterLayer(result["OUTPUT"], f"{dem_layer.name()}_UTM")
    if not out_layer.isValid():
        raise RuntimeError(f"Failed to load reprojected DEM from {result['OUTPUT']}")
    return out_layer
