# -*- coding: utf-8 -*-
"""Synthetic folds for testing the boundary model against a known surface.

The terrain and the true bedding surface are two independent formulas. Boundary
outcrops sit where ``terrain - Z_true = 0``; attitude outcrops sit on the ground away
from that line, with the true strike and dip of the surface at that place.
Pure numpy: no QGIS needed. Used by ``test_fold_synthetic`` and by the comparison
script in ``testdata_matsumoto/synth_fold``.
"""

import math

import numpy as np

SIZE_M = 2000.0
BASE_Z = 900.0
AMPLITUDE_M = 100.0
WAVELENGTH_M = 1500.0  # tight; the gentle variant used in tests is 3000 m
AXIS_TREND_DEG = 30.0
PLUNGE_DEG = 4.0
ATTITUDE_GAP_M = 30.0  # attitudes stay at least this far above or below the surface
NEAR_BOUNDARY_M = 20.0

FOLDS = {
    "anticline": (1.0, 0.0),
    "syncline": (-1.0, 0.0),
    "plunging_anticline": (1.0, PLUNGE_DEG),
    "plane": (0.0, 8.0),
}


class Fold:
    """``z_true(x, y)`` of one fold shape and the terrain it is cut by."""

    def __init__(self, name, wavelength=WAVELENGTH_M):
        self.name = name
        self.wavelength = float(wavelength)
        self.sign, plunge = FOLDS[name]
        self.tan_plunge = math.tan(math.radians(plunge))
        theta = math.radians(AXIS_TREND_DEG)
        self.axis = (math.sin(theta), math.cos(theta))  # east, north of the fold axis
        self.across = (math.cos(theta), -math.sin(theta))

    def z_true(self, x, y):
        x, y = np.asarray(x, float), np.asarray(y, float)
        u = x * self.across[0] + y * self.across[1]
        w = x * self.axis[0] + y * self.axis[1]
        crest = np.cos(2 * math.pi * (u - 600.0) / self.wavelength)
        return BASE_Z + self.sign * AMPLITUDE_M * crest - self.tan_plunge * (w - 1000.0)

    @staticmethod
    def terrain(x, y):
        x, y = np.asarray(x, float), np.asarray(y, float)
        return (
            BASE_Z
            + 70.0 * np.sin(2 * math.pi * x / 900.0 + 0.5)
            + 60.0 * np.cos(2 * math.pi * y / 700.0)
            + 0.03 * (x - 1000.0)
        )

    def delta(self, x, y):
        return self.terrain(x, y) - self.z_true(x, y)

    def strike_dip(self, x, y, h=0.5):
        """RHR strike and dip (degrees) of the true surface at a point."""
        gx = (self.z_true(x + h, y) - self.z_true(x - h, y)) / (2 * h)
        gy = (self.z_true(x, y + h) - self.z_true(x, y - h)) / (2 * h)
        dip = math.degrees(math.atan(math.hypot(gx, gy)))
        dip_direction = math.degrees(math.atan2(-gx, -gy)) % 360.0
        return (dip_direction - 90.0) % 360.0, dip


def _boundary_point(fold, x, y_hint):
    """A point on the line ``terrain == z_true`` on the meridian nearest ``x`` (``y`` nearest ``y_hint``)."""
    for shift in (0.0, 100.0, -100.0, 200.0, -200.0, 300.0, -300.0, 450.0, -450.0):
        try:
            return _boundary_on_meridian(fold, x + shift, y_hint)
        except ValueError:
            continue
    raise ValueError(f"{fold.name}: no boundary near x={x}")


def _boundary_on_meridian(fold, x, y_hint):
    ys = np.linspace(0.0, SIZE_M, 4001)
    d = fold.delta(np.full_like(ys, x), ys)
    crossings = np.where(np.sign(d[:-1]) * np.sign(d[1:]) <= 0)[0]
    if len(crossings) == 0:
        raise ValueError(f"{fold.name}: no boundary at x={x}")
    k = crossings[np.argmin(np.abs(ys[crossings] - y_hint))]
    lo, hi = ys[k], ys[k + 1]
    for _ in range(60):
        mid = (lo + hi) / 2
        if np.sign(fold.delta(x, mid)) == np.sign(fold.delta(x, lo)):
            lo = mid
        else:
            hi = mid
    y = (lo + hi) / 2
    return float(x), float(y)


def _attitude_in(fold, rng, x0, x1, y0, y1):
    for _ in range(200):
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        if abs(fold.delta(x, y)) >= ATTITUDE_GAP_M:
            return float(x), float(y)
    raise ValueError(f"{fold.name}: no attitude site in the box")


def make_rows(fold, distribution, seed=0, noise=False, flip_one=False):
    """Outcrop rows ``[x, y, z, strike, dip, kind, label]`` and the true-surface truth.

    ``distribution`` is ``"uniform"`` (3 boundary points and 25 attitudes, one per
    cell of a 5 x 5 grid) or ``"biased"`` (2 boundary points and 6 attitudes, all in
    the south-west quarter). ``noise`` adds N(0, 3 deg) to strike and dip and
    N(0, 2 m) to the boundary elevations. ``flip_one`` reverses the dip direction of
    one attitude (a recording mistake).
    """
    rng = np.random.default_rng(seed)
    if distribution == "uniform":
        boundary_x = (400.0, 1000.0, 1600.0)
        sites = []
        cell = SIZE_M / 5
        for i in range(5):
            for j in range(5):
                sites.append(_attitude_in(fold, rng, i * cell, (i + 1) * cell, j * cell, (j + 1) * cell))
    elif distribution == "biased":
        boundary_x = (300.0, 700.0)
        sites = [_attitude_in(fold, rng, 100.0, 900.0, 100.0, 900.0) for _ in range(6)]
    else:
        raise ValueError(distribution)
    rows = []
    for x in boundary_x:
        bx, by = _boundary_point(fold, x, 800.0)
        z = float(fold.terrain(bx, by)) + (rng.normal(0, 2.0) if noise else 0.0)
        rows.append([bx, by, z, None, None, "boundary", "A/B"])
    for k, (x, y) in enumerate(sites):
        strike, dip = fold.strike_dip(x, y)
        if noise:
            strike, dip = (strike + rng.normal(0, 3.0)) % 360.0, float(np.clip(dip + rng.normal(0, 3.0), 1.0, 85.0))
        label = "A" if fold.delta(x, y) > 0 else "B"
        rows.append([x, y, float(fold.terrain(x, y)), strike, dip, "attitude", label])
    flipped = None
    if flip_one:
        index = len(boundary_x) + len(sites) // 2  # an attitude near the middle of the list
        rows[index][3] = (rows[index][3] + 180.0) % 360.0
        flipped = index + 1  # 1-based row number
    return rows, flipped


def convex_hull(points):
    """Counter-clockwise hull (monotone chain) of ``(x, y)`` tuples."""
    pts = sorted(set(map(tuple, points)))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and (
                (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])
            ) <= 0:
                out.pop()
            out.append(p)
        return out

    lower, upper = half(pts), half(reversed(pts))
    return lower[:-1] + upper[:-1]


def inside_hull(hull, x, y):
    """Boolean array: point (x, y) lies inside or on the counter-clockwise hull."""
    inside = np.ones(np.shape(x), bool)
    for (x0, y0), (x1, y1) in zip(hull, hull[1:] + hull[:1]):
        inside &= (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0) >= 0
    return inside


def eval_grid(n=60):
    axis = np.linspace(0.0, SIZE_M, n)
    gx, gy = np.meshgrid(axis, axis)
    return gx.ravel(), gy.ravel()


def error_metrics(fold, rows, model_z, gx, gy):
    """Elevation errors (m) of a model surface against the true one, by region."""
    err = np.asarray(model_z, float) - fold.z_true(gx, gy)
    near = np.abs(fold.delta(gx, gy)) < NEAR_BOUNDARY_M
    hull = convex_hull([(r[0], r[1]) for r in rows])
    outside = ~inside_hull(hull, gx, gy)

    def stat(mask):
        if not mask.any():
            return {"rmse": None, "max": None, "cells": 0}
        e = err[mask]
        return {"rmse": float(np.sqrt(np.mean(e**2))), "max": float(np.max(np.abs(e))), "cells": int(mask.sum())}

    return {"all": stat(np.ones_like(near)), "near_boundary": stat(near), "outside_hull": stat(outside)}
