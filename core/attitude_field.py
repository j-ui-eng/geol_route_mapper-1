# -*- coding: utf-8 -*-
"""Smoothed bedding field and the surface that follows it from boundary points.

Every reading becomes an upward unit normal; normals are averaged with inverse
distance weights (never the angles), and the average gives a local gradient
``(dz/dx, dz/dy) = (-nx/nz, -ny/nz)``. The surface at a point is the elevation of a
boundary point plus the integral of that gradient along the straight line from the
boundary point to it. With several boundary points the integrals are blended by
inverse squared distance, so the surface passes through every one of them.

Limit: the gradient field of averaged readings is not conservative, so the integral
depends on the path. Straight paths are used, and the result is exact for uniform
readings and approximate for strongly bent ones.
"""

import math

import numpy as np

from .boundary_rows import KIND, KIND_ATTITUDE, LABEL, X, Y, Z, split_label
from .errors import ModelInputError
from .structure_modeler import strike_dip_to_normal

INTEGRATION_STEPS = 24
MIN_MEAN_LENGTH = 0.2  # below this the readings cancel out (opposing steep dips)
MAX_SLOPE_DEG = 85.0
SOFTENING_RATIO = 0.25  # of the median nearest-neighbour distance
SOFTENING_FLOOR_M = 1.0
ANCHOR_EPS_M = 1.0e-6
NEAR_M = 0.5  # a reading this close to the surface is neither above nor below
CHUNK = 8192


def softening_length(xy):
    """Smoothing distance ``h``: a quarter of the median spacing, at least 1 m."""
    if len(xy) < 2:
        return SOFTENING_FLOOR_M
    spacing = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    np.fill_diagonal(spacing, np.inf)
    median = float(np.median(spacing.min(axis=1)))
    if median <= 0.0:
        return SOFTENING_FLOOR_M
    return max(SOFTENING_RATIO * median, SOFTENING_FLOOR_M)


def normal_to_strike_dip(normal):
    """RHR strike and dip (degrees) of an upward normal."""
    nx, ny, nz = normal
    strike = (math.degrees(math.atan2(nx, ny)) - 90.0) % 360.0
    return strike, math.degrees(math.atan2(math.hypot(nx, ny), nz))


class AttitudeField:
    """Distance-weighted mean of bedding normals, as a gradient field."""

    def __init__(self, readings):
        """``readings``: ``(x, y, strike_deg, dip_deg)`` tuples, at least one."""
        readings = list(readings)
        if not readings:
            raise ModelInputError(
                "参考にする姿勢がありません。",
                "走向・傾斜のある露頭と、参考にする区分を選んでください。",
            )
        self.xy = np.array([[r[0], r[1]] for r in readings], dtype=np.float64)
        self.normals = np.array(
            [strike_dip_to_normal(float(r[2]), float(r[3])) for r in readings], dtype=np.float64
        )
        self.h = softening_length(self.xy)
        self.min_length = math.inf
        self.clamped = 0

    def mean_normal(self, x, y):
        """Averaged (not yet unit) normals at the points, shape ``(M, 3)``."""
        x = np.atleast_1d(np.asarray(x, dtype=np.float64))
        y = np.atleast_1d(np.asarray(y, dtype=np.float64))
        d2 = (x[:, None] - self.xy[None, :, 0]) ** 2 + (y[:, None] - self.xy[None, :, 1]) ** 2
        weight = 1.0 / (d2 + self.h * self.h)
        return (weight @ self.normals) / weight.sum(axis=1, keepdims=True)

    def gradient(self, x, y):
        """``(dz/dx, dz/dy)`` at the points; slopes beyond 85° are cut back and counted."""
        mean = self.mean_normal(x, y)
        length = np.linalg.norm(mean, axis=1)
        self.min_length = min(self.min_length, float(length.min()))
        if self.min_length < MIN_MEAN_LENGTH:
            raise ModelInputError(
                "参考にした姿勢が互いに打ち消し合い、平均の向きを決められません（対立する急傾斜の混在）。",
                "別構造の姿勢を「参考にする姿勢」から外すか、走向・傾斜を確認してください。",
            )
        slope = np.hypot(mean[:, 0], mean[:, 1]) / mean[:, 2]
        limit = math.tan(math.radians(MAX_SLOPE_DEG))
        over = slope > limit
        self.clamped += int(over.sum())
        scale = np.where(over, limit / np.maximum(slope, 1e-12), 1.0)
        return -mean[:, 0] / mean[:, 2] * scale, -mean[:, 1] / mean[:, 2] * scale

    def warnings(self):
        """Japanese notes about what the guards did."""
        if not self.clamped:
            return []
        return [
            f"局所傾斜が {MAX_SLOPE_DEG:.0f}° を超える箇所が {self.clamped} 地点あり、"
            f"{MAX_SLOPE_DEG:.0f}° に抑えて計算しました。急傾斜の姿勢を確認してください。"
        ]


def _anchor_surface(anchor, field, x, y, steps):
    """Elevation at ``(x, y)`` reached from one boundary point by integrating the gradient."""
    ax, ay, az = anchor
    dx, dy = x - ax, y - ay
    total = np.zeros_like(x)
    for k in range(steps):
        t = (k + 0.5) / steps  # midpoint rule
        gx, gy = field.gradient(ax + t * dx, ay + t * dy)
        total += gx * dx + gy * dy
    return az + total / steps


def _blend(anchors, surfaces, x, y):
    """Inverse squared distance blend; at a boundary point that point's own value."""
    if len(anchors) == 1:
        return surfaces[0]
    distance = np.array([np.hypot(x - a[0], y - a[1]) for a in anchors])
    weight = 1.0 / np.maximum(distance, ANCHOR_EPS_M) ** 2
    blended = (weight * surfaces).sum(axis=0) / weight.sum(axis=0)
    on_anchor = distance.min(axis=0) < ANCHOR_EPS_M
    nearest = distance.argmin(axis=0)
    exact = surfaces[nearest, np.arange(len(x))]
    return np.where(on_anchor, exact, blended)


def stratum_elevation(anchors, field, x, y, steps=INTEGRATION_STEPS):
    """Surface elevation at the points ``(x, y)`` (flat arrays).

    ``anchors``: ``(x, y, z)`` of the boundary points the surface must pass through.
    """
    anchors = [tuple(float(v) for v in a[:3]) for a in anchors]
    x = np.asarray(x, dtype=np.float64).ravel()
    y = np.asarray(y, dtype=np.float64).ravel()
    result = np.empty_like(x)
    for start in range(0, len(x), CHUNK):
        part = slice(start, start + CHUNK)
        px, py = x[part], y[part]
        surfaces = np.array([_anchor_surface(a, field, px, py, steps) for a in anchors])
        result[part] = _blend(anchors, surfaces, px, py)
    return result


def coarse_axes(count, limit):
    """Pixel-centre positions (in pixel units) of a coarse grid covering ``count`` pixels."""
    number = min(count, limit)
    return np.linspace(0.5, count - 0.5, number)


def upsample(coarse, rows, cols):
    """Bilinear resample of a coarse grid onto ``rows`` x ``cols`` pixel centres.

    The coarse grid has its first and last nodes on the first and last pixel centres, so
    the whole DEM is covered, edges included.
    """
    coarse_rows, coarse_cols = coarse.shape
    if (coarse_rows, coarse_cols) == (rows, cols):
        return coarse

    def axis(count, coarse_count):
        position = np.linspace(0.0, coarse_count - 1.0, count) if count > 1 else np.zeros(1)
        low = np.minimum(np.floor(position).astype(int), max(coarse_count - 2, 0))
        return low, position - low

    row_low, row_frac = axis(rows, coarse_rows)
    col_low, col_frac = axis(cols, coarse_cols)
    row_high = np.minimum(row_low + 1, coarse_rows - 1)
    col_high = np.minimum(col_low + 1, coarse_cols - 1)
    top = coarse[row_low][:, col_low] * (1 - col_frac) + coarse[row_low][:, col_high] * col_frac
    bottom = coarse[row_high][:, col_low] * (1 - col_frac) + coarse[row_high][:, col_high] * col_frac
    return top * (1 - row_frac)[:, None] + bottom * row_frac[:, None]


def side_check(rows, target, labels, elevation_at):
    """Do the readings of the two units fall on opposite sides of the surface?

    For ``target`` ``"X/Y"`` every reference reading of unit ``X`` or ``Y`` gets
    ``d = z - surface`` (positive: above the surface). The majority sign of each unit
    gives its side; readings on the other side are reversed. Differences below 0.5 m
    count as neither. Returns a JSON-ready dict with ``judged`` False and a ``reason``
    when no decision is possible.
    """
    units = split_label(target)
    result = {"target": target, "judged": False, "reason": None, "units": {}, "reversed": []}
    if units is None:
        result["reason"] = "対象境界が「X/Y」の形でないため、両側の判定をしません。"
        return result
    points = [
        (number, row)
        for number, row in enumerate(rows, start=1)
        if row[KIND] == KIND_ATTITUDE and row[LABEL] in units and row[LABEL] in labels
    ]
    depth = {}
    if points:
        values = elevation_at([row[X] for _, row in points], [row[Y] for _, row in points])
        depth = {number: float(row[Z] - z) for (number, row), z in zip(points, values)}
    side = {}
    for unit in units:
        mine = [(n, r, depth[n]) for n, r in points if r[LABEL] == unit]
        above = sum(1 for _, _, d in mine if d >= NEAR_M)
        below = sum(1 for _, _, d in mine if d <= -NEAR_M)
        result["units"][unit] = {"above": above, "below": below, "near": len(mine) - above - below}
        side[unit] = 1 if above > below else -1 if below > above else 0
    undecided = [unit for unit in units if side[unit] == 0]
    if undecided:
        result["reason"] = (
            f"{'・'.join(undecided)} の参考姿勢が無いか、境界との差が {NEAR_M} m 未満、"
            "または両側が同数のため、判定できません。"
        )
        return result
    if side[units[0]] == side[units[1]]:
        result["reason"] = f"{units[0]} と {units[1]} の多数派が境界の同じ側にあるため、判定できません。"
        return result
    result["judged"] = True
    result["upper"] = units[0] if side[units[0]] > 0 else units[1]
    for number, row, d in ((n, r, depth[n]) for n, r in points):
        if abs(d) >= NEAR_M and (1 if d > 0 else -1) != side[row[LABEL]]:
            result["reversed"].append(
                {"no": number, "label": row[LABEL], "x": row[X], "y": row[Y], "d_m": round(d, 2)}
            )
    return result


