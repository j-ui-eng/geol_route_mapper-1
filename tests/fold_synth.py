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


# ----------------------------------------------------------------------
# Cut cases: several contacts with an unconformity or a fault (pure numpy)
# ----------------------------------------------------------------------
CUT_GRID_N = 50  # 40 m pixels over the 2 km box
FAULT_GAP_M = 60.0  # boundary points stay this far from the fault trace


def cut_grid(n=CUT_GRID_N):
    """Pixel-centre ``(X, Y, terrain)`` of the box."""
    cell = SIZE_M / n
    axis = (np.arange(n) + 0.5) * cell
    gx, gy = np.meshgrid(axis, axis)
    return gx, gy, Fold.terrain(gx, gy)


def strike_dip_of(surface, x, y, h=0.5):
    """RHR strike and dip (degrees) of any elevation function at a point."""
    gx = (surface(x + h, y) - surface(x - h, y)) / (2 * h)
    gy = (surface(x, y + h) - surface(x, y - h)) / (2 * h)
    dip = math.degrees(math.atan(math.hypot(gx, gy)))
    return (math.degrees(math.atan2(-gx, -gy)) - 90.0) % 360.0, dip


def trace_points(surface, accept, n, rng, region=(0.0, SIZE_M, 0.0, SIZE_M)):
    """``n`` points spread along ``terrain == surface`` where ``accept(x, y)`` holds."""
    x0, x1, y0, y1 = region
    axis_x, axis_y = np.linspace(x0, x1, 301), np.linspace(y0, y1, 301)
    gx, gy = np.meshgrid(axis_x, axis_y)
    d = Fold.terrain(gx, gy) - surface(gx, gy)
    flip = np.sign(d[:, :-1]) * np.sign(d[:, 1:]) < 0
    rows, cols = np.nonzero(flip)
    t = d[rows, cols] / (d[rows, cols] - d[rows, cols + 1])
    xs, ys = axis_x[cols] + t * (axis_x[1] - axis_x[0]), axis_y[rows]
    keep = np.array([bool(accept(x, y)) for x, y in zip(xs, ys)], dtype=bool)
    xs, ys = xs[keep], ys[keep]
    if len(xs) < n:
        raise ValueError(f"only {len(xs)} trace points for {n} wanted")
    order = np.argsort(xs + 0.37 * ys)
    pick = order[np.round(np.linspace(0, len(order) - 1, n)).astype(int)]
    jitter = rng.uniform(-0.2, 0.2, n) * (axis_x[1] - axis_x[0]) * 3
    return [(float(xs[k]), float(ys[k])) for k in pick], jitter


def unit_sites(unit_at, gaps, unit, n, rng, region):
    """``n`` ground points in ``unit``, at least ``ATTITUDE_GAP_M`` from every surface in ``gaps``."""
    x0, x1, y0, y1 = region
    found = []
    for _ in range(4000):
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        z = float(Fold.terrain(x, y))
        if unit_at(x, y, z) == unit and all(abs(z - float(s(x, y))) >= ATTITUDE_GAP_M for s in gaps):
            found.append((float(x), float(y)))
            if len(found) == n:
                return found
    raise ValueError(f"no site for unit {unit}")


def _noisy(rng, strike, dip, noise):
    if noise:
        strike, dip = strike + rng.normal(0, 3.0), max(1.0, dip + rng.normal(0, 3.0))
    return round(float(strike) % 360.0, 2), round(float(dip), 2)


def _boundary_row(rng, x, y, label, noise, reading=None):
    z = float(Fold.terrain(x, y)) + (rng.normal(0, 2.0) if noise else 0.0)
    strike, dip = (None, None) if reading is None else _noisy(rng, *reading, noise)
    return [x, y, z, strike, dip, "boundary", label]


def _attitude_row(rng, x, y, label, reading, noise):
    strike, dip = _noisy(rng, *reading, noise)
    return [x, y, float(Fold.terrain(x, y)), strike, dip, "attitude", label]


def _units(labels):
    return [{"label": u, "order": i, "colour": None} for i, u in enumerate(labels)]


def _contact(label, units, relation="conformable", priority=0):
    return {"label": label, "relation": relation, "priority": priority, "units": list(units)}


class UnconformityCase:
    """Two conformable beds below an unconformity ``U`` and a conformable pair above it.

    Units from the top: ``Y1, Y2`` (above ``U``), ``P, Q, R`` (below). The old beds dip about 9
    degrees and are cut by ``U`` (about 5 degrees), so ``P/Q`` and ``Q/R`` exist only where
    they lie below ``U``; ``Y1/Y2`` lies above it everywhere.
    """

    UNITS = ("Y1", "Y2", "P", "Q", "R")

    def __init__(self):
        self.surfaces = {
            "Y1/Y2": lambda x, y: self.surfaces["U"](x, y) + 80.0 - 0.04 * (x - 1000.0),
            "U": lambda x, y: BASE_Z + 0.06 * (x - 1000.0) + 0.06 * (y - 1000.0),
            "P/Q": lambda x, y: 860.0 + 0.15 * (x - 1000.0) - 0.05 * (y - 1000.0) + 25.0 * np.cos(2 * math.pi * x / 3000.0),
            "Q/R": lambda x, y: self.surfaces["P/Q"](x, y) - 70.0,
        }
        self.strat = {
            "units": _units(self.UNITS),
            "contacts": [
                _contact("Y1/Y2", ["Y1", "Y2"]),
                _contact("U", ["Y2", "P"], "unconformable", 1),
                _contact("P/Q", ["P", "Q"]),
                _contact("Q/R", ["Q", "R"]),
            ],
        }
        self.reference = {"Y1": "Y1/Y2", "Y2": "Y1/Y2", "P": "P/Q", "Q": "P/Q", "R": "Q/R"}

    def truth_surface(self, label, x, y, terrain):
        return self.surfaces[label](x, y)

    def truth_valid(self, label, x, y, terrain):
        return np.asarray(self.valid_at(label, x, y)) & np.isfinite(terrain)

    def valid_at(self, label, x, y):
        s, u = self.surfaces[label](x, y), self.surfaces["U"](x, y)
        return {"U": True, "Y1/Y2": s >= u}.get(label, s <= u)

    def units_from(self, surface_of, z):
        """Unit index per pixel from ``surface_of(label)`` arrays (NaN counts as 'not above')."""
        with np.errstate(invalid="ignore"):
            above_u = z >= surface_of("U")
            young = np.where(z >= surface_of("Y1/Y2"), 0, 1)
            old = np.where(z >= surface_of("P/Q"), 2, np.where(z >= surface_of("Q/R"), 3, 4))
        return np.where(above_u, young, old)

    def unit_at(self, x, y, z):
        return self.UNITS[int(self.units_from(lambda k: self.surfaces[k](x, y), z))]

    def make_rows(self, distribution="uniform", seed=0, noise=False):
        rng = np.random.default_rng(seed)
        region = (0.0, SIZE_M, 0.0, SIZE_M) if distribution == "uniform" else (0.0, 1500.0, 0.0, 1500.0)
        rows = []
        for label, surface in self.surfaces.items():
            accept = (lambda x, y: True) if label == "U" else (lambda x, y, k=label: self.valid_at(k, x, y))
            points, _ = trace_points(surface, accept, 6 if label == "U" else 4, rng, region)
            for x, y in points:
                reading = strike_dip_of(surface, x, y) if label == "U" else None
                rows.append(_boundary_row(rng, x, y, label, noise, reading))
        gaps = list(self.surfaces.values())
        for unit, label in self.reference.items():
            for x, y in unit_sites(self.unit_at, gaps, unit, 4, rng, region):
                rows.append(_attitude_row(rng, x, y, unit, strike_dip_of(self.surfaces[label], x, y), noise))
        return rows


class FaultCase:
    """An anticline cut by an oblique fault ``F1`` (strike 60, dip 70) with a 40 m vertical throw.

    Units ``A`` (above) and ``B`` share the contact ``A/B``. The block on the terrain-above
    side of the fault plane is raised by the throw. ``F1`` carries its own readings.
    """

    STRIKE_DEG, DIP_DEG, THROW_M = 60.0, 70.0, 40.0

    def __init__(self, wavelength=3000.0):
        self.fold = Fold("anticline", wavelength)
        theta = math.radians(self.STRIKE_DEG)
        self.normal = (math.cos(theta), -math.sin(theta))  # horizontal, towards the dip
        self.slope = math.tan(math.radians(self.DIP_DEG))
        self.surfaces = {"F1": self.fault_z, "A/B": self.contact_z}
        self.strat = {
            "units": _units(("A", "B")),
            "contacts": [_contact("A/B", ["A", "B"]), _contact("F1", [], "fault", 1)],
        }

    def fault_z(self, x, y):
        s = (np.asarray(x) - 1000.0) * self.normal[0] + (np.asarray(y) - 1000.0) * self.normal[1]
        return BASE_Z - self.slope * s

    def raised(self, x, y, z=None):
        z = Fold.terrain(x, y) if z is None else z
        return np.asarray(z) >= self.fault_z(x, y)

    def truth_surface(self, label, x, y, terrain):
        return self.fault_z(x, y) if label == "F1" else self.contact_z(x, y, terrain)

    def truth_valid(self, label, x, y, terrain):
        return np.isfinite(terrain)

    def contact_z(self, x, y, z=None):
        return self.fold.z_true(x, y) + self.THROW_M * self.raised(x, y, z)

    def units_from(self, contact, z):
        with np.errstate(invalid="ignore"):
            return np.where(z >= contact, 0, 1)

    def unit_at(self, x, y, z):
        return "A" if z >= float(self.contact_z(x, y, z)) else "B"

    def make_rows(self, distribution="uniform", seed=0, noise=False, starve_raised=False):
        """``starve_raised`` leaves the raised block without boundary points and readings of ``A/B``."""
        rng = np.random.default_rng(seed)
        region = (0.0, SIZE_M, 0.0, SIZE_M) if distribution == "uniform" else (0.0, 1500.0, 0.0, 1500.0)
        rows = []
        for x, y in trace_points(self.fault_z, lambda x, y: True, 6, rng, region)[0]:
            rows.append(_boundary_row(rng, x, y, "F1", noise, strike_dip_of(self.fault_z, x, y)))
        far = lambda x, y: abs(float(Fold.terrain(x, y)) - float(self.fault_z(x, y))) >= FAULT_GAP_M  # noqa: E731
        want = lambda x, y: not (starve_raised and self.raised(x, y))  # noqa: E731
        points, _ = trace_points(self.contact_z, lambda x, y: far(x, y) and want(x, y), 8, rng, region)
        rows += [_boundary_row(rng, x, y, "A/B", noise) for x, y in points]
        gaps = [self.contact_z]
        for unit in ("A", "B"):
            for x, y in unit_sites(self.unit_at, gaps, unit, 10, rng, region):
                if want(x, y):
                    rows.append(_attitude_row(rng, x, y, unit, strike_dip_of(self.fold.z_true, x, y), noise))
        return rows


def dilate(mask, steps):
    """Boolean ``mask`` grown by ``steps`` pixels (square neighbourhood)."""
    out = mask.copy()
    for _ in range(steps):
        grown = out.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                shifted = np.roll(np.roll(out, dy, axis=0), dx, axis=1)
                if dy == -1:
                    shifted[-1, :] = False
                elif dy == 1:
                    shifted[0, :] = False
                if dx == -1:
                    shifted[:, -1] = False
                elif dx == 1:
                    shifted[:, 0] = False
                grown |= shifted
        out = grown
    return out


def edge_gap_px(truth, got, skip, limit=12):
    """Smallest ``k`` such that every pixel where ``got`` differs from ``truth`` (outside ``skip``)
    lies within ``k`` pixels of the truth edge; ``limit`` if none does."""
    wrong = (truth != got) & ~skip
    if not wrong.any():
        return 0
    edge = dilate(truth, 1) & dilate(~truth, 1)
    for k in range(1, limit + 1):
        if not (wrong & ~dilate(edge, k)).any():
            return k
    return limit


def cut_metrics(case, result, x, y, terrain):
    """Errors of a composed result (``surface_cutting.compose``) against the case's truth.

    Per contact: ``rmse`` and ``max`` (m, where both are valid), ``mismatch`` (share of all pixels
    that are valid in only one), ``gap_px`` (how far from the true edge the wrong pixels reach),
    ``ghosts`` (valid pixels beyond 2 px of a true cut: lines that should be gone) and
    ``eroded``. Pixels near the true fault trace are left out. Also ``units`` (share of pixels
    with the right unit) and, with a fault, ``fault_gap_px`` and ``band_cover``.
    """
    from geol_route_mapper.core.surface_cutting import fault_band

    exclusion = np.zeros(terrain.shape, dtype=bool)
    true_band = np.zeros(terrain.shape, dtype=bool)
    if hasattr(case, "fault_z"):
        true_band = fault_band(terrain - case.fault_z(x, y))
        exclusion = dilate(true_band, 2)
    out = {"contacts": {}}
    for label, got in result["contacts"].items():
        truth_s = np.asarray(case.truth_surface(label, x, y, terrain), float)
        tv = case.truth_valid(label, x, y, terrain)
        both = got["valid"] & tv & ~exclusion
        err = (got["stratum"] - truth_s)[both]
        edge = dilate(tv, 1) & dilate(~tv, 1)
        out["contacts"][label] = {
            "rmse": float(np.sqrt(np.mean(err**2))) if err.size else None,
            "max": float(np.abs(err).max()) if err.size else None,
            "mismatch": float(((tv != got["valid"]) & ~exclusion).sum() / tv.size),
            "gap_px": edge_gap_px(tv, got["valid"], exclusion),
            "ghosts": int((got["valid"] & ~tv & ~dilate(edge, 2) & ~exclusion).sum()),
            "eroded": got["eroded_share"],
            "outside_hull": got["outside_hull_share"],
        }
    names = result["contacts"]
    nan = np.full(terrain.shape, np.nan)
    got_s = lambda k: result["contacts"][k]["stratum"] if k in names else nan  # noqa: E731
    true_s = lambda k: np.asarray(case.truth_surface(k, x, y, terrain), float)  # noqa: E731
    keys = list(case.surfaces)
    same = case.units_from(got_s, terrain) == case.units_from(true_s, terrain) if isinstance(case, UnconformityCase) \
        else case.units_from(got_s("A/B"), terrain) == case.units_from(true_s("A/B"), terrain)
    out["units"] = float(same[~exclusion].mean())
    if hasattr(case, "fault_z") and "F1" in names:
        truth_pos = (terrain - case.fault_z(x, y)) >= 0
        fault_dz = names["F1"]["delta_z"]
        out["fault_gap_px"] = edge_gap_px(truth_pos, np.where(np.isfinite(fault_dz), fault_dz >= 0, False), ~np.isfinite(fault_dz))
        out["band_cover"] = float((dilate(names["A/B"]["band"], 1) & true_band).sum() / max(true_band.sum(), 1))
    del keys
    return out
