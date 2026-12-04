# -*- coding: utf-8 -*-
"""NumPy-only surface models z(x, y) and control point validation.

Outcrops are ``(x, y, z, strike_deg, dip_deg)`` tuples in RHR, projected metres.
"""

import math

import numpy as np

COLLINEAR_RATIO = 1.0e-3
ALPHA_DEFAULT = 1.0 / 3.0
ALPHA_MAX = 0.9
SIGMA_DEFAULT = 0.5


def check_no_duplicates(xy):
    """Raise ValueError when two control points share the same position."""
    seen = {}
    for index, (x, y) in enumerate(np.asarray(xy, dtype=np.float64)[:, :2], start=1):
        key = (float(x), float(y))
        if key in seen:
            raise ValueError(f"{seen[key]} 点目と {index} 点目の座標が重複しています。")
        seen[key] = index


def check_not_collinear(xy, ratio=COLLINEAR_RATIO):
    """Raise ValueError when points lie (nearly) on one straight line."""
    pts = np.asarray(xy, dtype=np.float64)[:, :2]
    s = np.linalg.svd(pts - pts.mean(axis=0), compute_uv=False)
    if len(s) < 2 or s[0] == 0.0 or s[1] / s[0] < ratio:
        raise ValueError("測定点が一直線上に並んでいます。")


def gradient(strike_deg, dip_deg):
    """Return (dz/dx, dz/dy) of the bedding plane for an RHR attitude."""
    if not (0.0 <= strike_deg <= 360.0 and 0.0 <= dip_deg < 90.0):
        raise ValueError(f"走向・傾斜が範囲外です: {strike_deg} / {dip_deg}")
    direction = math.radians(strike_deg + 90.0)
    slope = math.tan(math.radians(dip_deg))
    return -slope * math.sin(direction), -slope * math.cos(direction)


def two_point_surface(x, y, outcrops, alpha=ALPHA_DEFAULT):
    """Blend two outcrop planes along the A-B direction.

    Outside the segment each outcrop's own plane is used. Inside, the profile is a
    cubic Bezier whose handle length ``alpha`` (fraction of A-B) keeps both end
    elevations and gradients; ``alpha = 1/3`` equals cubic Hermite interpolation.
    Small values concentrate bending at the outcrops, large values in the middle.
    """
    if len(outcrops) != 2:
        raise ValueError(f"2 点間補間には露頭がちょうど 2 点必要です (現在 {len(outcrops)} 点)。")
    if not 0.0 < alpha <= ALPHA_MAX:
        raise ValueError(f"滑らかさ α は 0 より大きく {ALPHA_MAX} 以下にしてください。")
    check_no_duplicates(outcrops_xy(outcrops))

    a, b = sorted(outcrops, key=lambda o: (o[0], o[1]))
    ax, ay, az = (float(v) for v in a[:3])
    bx, by, bz = (float(v) for v in b[:3])
    ga, gb = gradient(a[3], a[4]), gradient(b[3], b[4])
    length = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / length, (by - ay) / length

    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    t = ((x - ax) * ux + (y - ay) * uy) / length
    s = -(x - ax) * uy + (y - ay) * ux

    # Find the curve parameter u with x(u) = t (x(u) is monotonic for alpha <= 1).
    target = np.clip(t, 0.0, 1.0)
    low, high = np.zeros_like(target), np.ones_like(target)
    for _ in range(40):
        mid = 0.5 * (low + high)
        v = 1.0 - mid
        pos = 3 * alpha * mid * v**2 + 3 * (1 - alpha) * mid**2 * v + mid**3
        low = np.where(pos < target, mid, low)
        high = np.where(pos < target, high, mid)
    u = 0.5 * (low + high)
    v = 1.0 - u

    z0 = az + (-ga[0] * uy + ga[1] * ux) * s
    z1 = bz + (-gb[0] * uy + gb[1] * ux) * s
    m0 = length * (ga[0] * ux + ga[1] * uy)
    m1 = length * (gb[0] * ux + gb[1] * uy)
    inside = (
        v**3 * z0
        + 3 * u * v**2 * (z0 + alpha * m0)
        + 3 * u**2 * v * (z1 - alpha * m1)
        + u**3 * z1
    )
    plane_a = az + ga[0] * (x - ax) + ga[1] * (y - ay)
    plane_b = bz + gb[0] * (x - bx) + gb[1] * (y - by)
    return np.where(t < 0.0, plane_a, np.where(t > 1.0, plane_b, inside))


def outcrops_xy(outcrops):
    """Return the (N, 2) horizontal positions of outcrop tuples."""
    return np.array([[o[0], o[1]] for o in outcrops], dtype=np.float64)


def fit_hermite_rbf(outcrops, sigma=SIGMA_DEFAULT, regularization=1.0e-8):
    """Fit a Gaussian RBF matching elevation and gradient, plus a linear trend.

    The linear term keeps the surface following the regional plane away from data
    instead of falling back to 0 m. ``sigma`` is relative to the median spacing.

    Returns:
        callable: ``evaluate(x, y) -> z``.
    """
    if not outcrops:
        raise ValueError("露頭が 1 点以上必要です。")
    if sigma <= 0:
        raise ValueError("rbf_sigma は 0 より大きくしてください。")
    xy = outcrops_xy(outcrops)
    check_no_duplicates(xy)

    n = len(outcrops)
    center = xy.mean(axis=0)
    dist = np.sqrt(((xy[:, None, :] - xy[None, :, :]) ** 2).sum(axis=2))
    scale = float(np.median(dist[dist > 0])) if n > 1 else 1000.0
    p = (xy - center) / scale
    z = np.array([o[2] for o in outcrops], dtype=np.float64)
    z_mean = z.mean()
    grad = np.array([gradient(o[3], o[4]) for o in outcrops]) * scale
    rhs = np.concatenate([z - z_mean, grad[:, 0], grad[:, 1]])

    s2 = float(sigma) ** 2
    dx = p[:, None, 0] - p[None, :, 0]
    dy = p[:, None, 1] - p[None, :, 1]
    phi = np.exp(-(dx**2 + dy**2) / (2 * s2))
    gx, gy = dx / s2 * phi, dy / s2 * phi
    gxy = -dx * dy / s2**2 * phi
    kernel = np.block(
        [
            [phi, gx, gy],
            [-gx, (1 / s2 - dx**2 / s2**2) * phi, gxy],
            [-gy, gxy, (1 / s2 - dy**2 / s2**2) * phi],
        ]
    )
    ones, zeros = np.ones(n), np.zeros(n)
    poly = np.vstack(
        [
            np.column_stack([ones, p[:, 0], p[:, 1]]),
            np.column_stack([zeros, ones, zeros]),
            np.column_stack([zeros, zeros, ones]),
        ]
    )
    system = np.block(
        [[kernel + np.eye(3 * n) * regularization, poly], [poly.T, np.zeros((3, 3))]]
    )
    full_rhs = np.concatenate([rhs, np.zeros(3)])
    solution = np.linalg.lstsq(system, full_rhs, rcond=None)[0]
    weights, trend = solution[: 3 * n], solution[3 * n :]

    residual = np.abs(kernel @ weights + poly @ trend - rhs).max()
    if residual > 1.0e-3 * max(1.0, np.abs(rhs).max()):
        raise ValueError(
            "補間の解が不安定です。滑らかさ (sigma) を小さくするか、近接した露頭を整理してください。"
        )

    def evaluate(x, y):
        px = (np.asarray(x, dtype=np.float64) - center[0]) / scale
        py = (np.asarray(y, dtype=np.float64) - center[1]) / scale
        out = z_mean + trend[0] + trend[1] * px + trend[2] * py
        # One outcrop at a time: memory stays at a few grids regardless of N.
        for j in range(n):
            ex, ey = px - p[j, 0], py - p[j, 1]
            bell = np.exp(-(ex**2 + ey**2) / (2 * s2))
            out = out + bell * (weights[j] + (weights[n + j] * ex + weights[2 * n + j] * ey) / s2)
        return out

    return evaluate


def detrended(points, interpolate):
    """``interpolate`` applied to the residuals from the best-fit plane.

    Radial basis functions without a polynomial term cannot reproduce even a
    tilted plane, and drift towards 0 m away from the data.

    Args:
        points: ``(x, y, z)`` control points, not all on one line.
        interpolate: ``f(x, y, residual) -> surface(x_grid, y_grid)``.

    Returns:
        callable: ``evaluate(x, y) -> z``.
    """
    pts = np.asarray(points, dtype=np.float64)[:, :3]
    center = pts[:, :2].mean(axis=0)

    def design(x, y):
        return np.stack([np.ones_like(x), x - center[0], y - center[1]], axis=-1)

    plane = np.linalg.lstsq(design(pts[:, 0], pts[:, 1]), pts[:, 2], rcond=None)[0]
    residual = pts[:, 2] - design(pts[:, 0], pts[:, 1]) @ plane
    # Points that already lie on a plane need no correction.
    local = None
    if np.abs(residual).max() > 1.0e-6:
        local = interpolate(pts[:, 0], pts[:, 1], residual)

    def evaluate(x, y):
        x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
        trend = design(x, y) @ plane
        return trend if local is None else trend + local(x, y)

    return evaluate


def line_surface(x, y, line_xy, z0, strike_deg, dip_deg):
    """Surface made by shifting one drawn structure contour down/up dip.

    The line is at elevation ``z0``. Points beyond the along-strike extent of the
    line are NaN.

    Raises:
        ValueError: If the line doubles back along the strike direction.
    """
    pts = np.asarray(line_xy, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 2:
        raise ValueError("線には 2 点以上の頂点が必要です。")
    if not 0.0 < dip_deg < 90.0:
        raise ValueError("線からの作成では傾斜を 0 より大きく 90 未満にしてください。")
    strike = math.radians(strike_deg)
    ex, ey = math.sin(strike), math.cos(strike)  # along strike
    dx, dy = ey, -ex  # down dip
    origin = pts[0]
    rel = pts - origin
    along = rel[:, 0] * ex + rel[:, 1] * ey
    across = rel[:, 0] * dx + rel[:, 1] * dy
    steps = np.diff(along)
    if np.all(steps < 0):
        along, across = along[::-1], across[::-1]
    elif not np.all(steps > 0):
        raise ValueError("線が走向方向に折り返しています。走向の値と線の形を確認してください。")

    rx = np.asarray(x, dtype=np.float64) - origin[0]
    ry = np.asarray(y, dtype=np.float64) - origin[1]
    line_across = np.interp(rx * ex + ry * ey, along, across, left=np.nan, right=np.nan)
    return z0 - math.tan(math.radians(dip_deg)) * (rx * dx + ry * dy - line_across)
