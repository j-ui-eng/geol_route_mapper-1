# -*- coding: utf-8 -*-
"""Move the positions and strikes of a stored trial into another CRS."""

import copy

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)

from .azimuth import grid_convergence
from .utils import crs_text


def reproject_trial(trial_data, target):
    """A copy of ``trial_data`` in ``target``; unchanged if already there.

    The stored strikes are the entered ones, so only the recorded grid
    correction is adjusted, by the change of grid convergence.
    """
    source = QgsCoordinateReferenceSystem(trial_data.get("crs") or "")
    if not source.isValid() or source == target:
        return trial_data
    result = copy.deepcopy(trial_data)
    transform = QgsCoordinateTransform(source, target, QgsProject.instance())

    def move(x, y):
        point = transform.transform(QgsPointXY(x, y))
        return point.x(), point.y()

    params = result["params"]
    anchor = None
    if "x0" in params:
        anchor = (params["x0"], params["y0"])
        params["x0"], params["y0"] = move(*anchor)
    for key in ("control_points", "outcrop_attitudes", "outcrops"):
        rows = params.get(key) or []
        if rows:
            anchor = anchor or tuple(rows[0][:2])
            params[key] = [[*move(row[0], row[1]), *row[2:]] for row in rows]
    if params.get("line_xy"):
        anchor = tuple(params["line_xy"][0])
        params["line_xy"] = [list(move(x, y)) for x, y in params["line_xy"]]
    if anchor:
        result["azimuth_correction_deg"] = (
            result.get("azimuth_correction_deg", 0.0)
            + grid_convergence(*move(*anchor), target)
            - grid_convergence(*anchor, source)
        )
    if result.get("extent"):
        rect = transform.transformBoundingBox(QgsRectangle(*result["extent"]))
        result["extent"] = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
    result["crs"] = crs_text(target)
    return result
