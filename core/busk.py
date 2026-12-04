# -*- coding: utf-8 -*-
"""Cylindrical surface through two outcrops made of circular arcs (Busk, 1929).

In the vertical section across strike, each dip is the tangent of an arc. When
the two outcrops lie on one circle the result is that circle (a parallel fold).
Otherwise two arcs that share a tangent are used, with equal tangent lengths;
that choice is this plugin's, not part of Busk's construction.
"""

import math

import numpy as np

MAX_STRIKE_DIFFERENCE = 15.0
_SAMPLES = 2000


def _mean_strike(first, second):
    difference = (second - first + 180.0) % 360.0 - 180.0
    if abs(difference) > MAX_STRIKE_DIFFERENCE:
        raise ValueError(
            f"2 露頭の走向の差が {abs(difference):.0f}° です。円弧法は走向がほぼ同じ"
            f"（差 {MAX_STRIKE_DIFFERENCE:.0f}° 以内）の場合に使います。"
            "傾斜の向きが逆の翼では、右手則の走向を逆向きにせず、傾斜の向きを確認してください。"
        )
    return (first + difference / 2.0) % 360.0


def _slope_angle(strike, dip, azimuth):
    """Tangent angle in the section of a bed with this attitude, along ``azimuth``."""
    down = math.tan(math.radians(dip)) * math.cos(math.radians(azimuth - strike - 90.0))
    return math.atan(-down)


def _arc(start, tangent, end):
    """Points along the arc (or line) leaving ``start`` along ``tangent`` to ``end``."""
    chord = end - start
    cross = tangent[0] * chord[1] - tangent[1] * chord[0]
    t = np.linspace(0.0, 1.0, _SAMPLES)
    if abs(cross) < 1.0e-9 * max(float(chord @ chord), 1.0):
        return start + t[:, None] * chord
    normal = np.array([-tangent[1], tangent[0]])
    radius = float(chord @ chord) / (2.0 * float(chord @ normal))
    center = start + radius * normal
    a0 = math.atan2(*(start - center)[::-1])
    a1 = math.atan2(*(end - center)[::-1])
    # Turn the way the tangent points.
    sweep = (a1 - a0) % (2.0 * math.pi)
    if radius < 0:
        sweep -= 2.0 * math.pi
    angles = a0 + t * sweep
    return center + abs(radius) * np.stack([np.cos(angles), np.sin(angles)], axis=1)


def section_curve(p0, angle0, p1, angle1):
    """``(u, z)`` samples of the two tangent arcs from ``p0`` to ``p1`` (u increasing)."""
    p0, p1 = np.asarray(p0, dtype=float), np.asarray(p1, dtype=float)
    t0 = np.array([math.cos(angle0), math.sin(angle0)])
    t1 = np.array([math.cos(angle1), math.sin(angle1)])
    v = p1 - p0
    tangents = t0 + t1
    spread = 2.0 * (1.0 - float(t0 @ t1))
    vv, vt = float(v @ v), float(v @ tangents)
    if spread > 1.0e-12:
        length = (-vt + math.sqrt(vt * vt + spread * vv)) / spread
    else:
        along = float(v @ t1)
        if along <= 1.0e-9:
            raise ValueError("この 2 露頭の組み合わせは円弧でつなげません。")
        length = vv / (4.0 * along)
    middle = (p0 + p1 + length * (t0 - t1)) / 2.0
    first = _arc(p0, t0, middle)
    # The second arc is built backwards from p1, then reversed.
    second = _arc(p1, -t1, middle)[::-1]
    curve = np.concatenate([first, second[1:]])
    if np.any(np.diff(curve[:, 0]) <= 0):
        raise ValueError("円弧が折り返すため、1 つの面として作れません。標高と傾斜を確認してください。")
    return curve[:, 0], curve[:, 1]


def busk_surface(x, y, outcrop_attitudes):
    """Elevation on the grid ``x``, ``y`` for two ``(x, y, z, strike, dip)`` outcrops.

    Outside the two outcrops the surface continues along each outcrop's tangent.
    The surface does not change along strike.
    """
    if len(outcrop_attitudes) != 2:
        raise ValueError("円弧法には、走向・傾斜のある露頭がちょうど 2 点必要です。")
    if any(att[4] >= 90.0 for att in outcrop_attitudes):
        raise ValueError("傾斜 90° の露頭には円弧法を使えません。")
    strike = _mean_strike(outcrop_attitudes[0][3], outcrop_attitudes[1][3])
    azimuth = math.radians(strike + 90.0)
    east, north = math.sin(azimuth), math.cos(azimuth)
    origin = outcrop_attitudes[0]
    points = []
    for px, py, pz, own_strike, dip in outcrop_attitudes:
        u = (px - origin[0]) * east + (py - origin[1]) * north
        points.append((u, pz, _slope_angle(own_strike, dip, strike + 90.0)))
    (u0, z0, a0), (u1, z1, a1) = sorted(points)
    if u1 - u0 < 1.0e-6:
        raise ValueError("2 露頭が走向方向に並んでいるため、断面の形を決められません。")
    cu, cz = section_curve((u0, z0), a0, (u1, z1), a1)

    u = (np.asarray(x, dtype=float) - origin[0]) * east + (np.asarray(y, dtype=float) - origin[1]) * north
    z = np.interp(u, cu, cz)
    z = np.where(u < u0, z0 + math.tan(a0) * (u - u0), z)
    return np.where(u > u1, z1 + math.tan(a1) * (u - u1), z)
