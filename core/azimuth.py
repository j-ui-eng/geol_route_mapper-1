# -*- coding: utf-8 -*-
"""Turn field azimuths (magnetic or true north) into grid azimuths of the DEM CRS."""

import copy
import math

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
)


def grid_convergence(x, y, crs):
    """Grid azimuth of true north at ``(x, y)``, in degrees (positive = east)."""
    geographic = QgsCoordinateReferenceSystem("EPSG:4326")
    context = QgsProject.instance()
    here = QgsCoordinateTransform(crs, geographic, context).transform(QgsPointXY(x, y))
    north = QgsCoordinateTransform(geographic, crs, context).transform(
        QgsPointXY(here.x(), here.y() + 0.001)
    )
    return math.degrees(math.atan2(north.x() - x, north.y() - y))


def azimuth_correction(declination_west, x, y, crs):
    """Degrees to add to a magnetic azimuth to get a grid azimuth.

    Args:
        declination_west (float): Magnetic declination, west positive (as published
            by GSI for Japan). 0 if the readings are already true-north.
    """
    return -float(declination_west) + grid_convergence(x, y, crs)


def corrected_params(mode, params, correction):
    """A copy of trial ``params`` with every strike rotated by ``correction``."""
    result = copy.deepcopy(params)
    if not correction:
        return result
    if mode == "planar":
        result["strike_deg"] = (result["strike_deg"] + correction) % 360.0
    elif mode == "boundary":
        for row in result.get("outcrops") or []:
            if row[3] not in (None, ""):
                row[3] = (float(row[3]) + correction) % 360.0
    else:
        result["outcrop_attitudes"] = [
            [x, y, z, (strike + correction) % 360.0, dip]
            for x, y, z, strike, dip in result.get("outcrop_attitudes") or []
        ]
    return result
