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


def _extract_xy_attitude(entry):
    """Extract ``(x, y, strike_deg, dip_deg)`` from a 4-tuple, 5-tuple, or dict."""
    if isinstance(entry, dict):
        return (
            float(entry["x"]),
            float(entry["y"]),
            entry.get("strike_rhr", entry.get("strike_deg")),
            entry.get("dip", entry.get("dip_deg")),
        )
    if len(entry) >= 5:
        return float(entry[0]), float(entry[1]), entry[3], entry[4]
    if len(entry) == 4:
        return float(entry[0]), float(entry[1]), entry[2], entry[3]
    raise ValueError(f"姿勢データの形式が不正です: {entry}")


def filter_dip_only_constraints(
    boundary_xy,
    dip_only_attitudes,
    dip_only_weight=0.5,
    dip_only_max_distance=None,
):
    """Validate and filter ``dip_only`` gradient constraints.

    Returns a list of ``(x, y, gx, gy, weight, strike_deg, dip_deg)`` tuples.
    """
    weight = float(dip_only_weight)
    if weight < 0.0:
        raise ValueError("dip_only_weight は 0 以上にしてください。")
    if dip_only_max_distance is not None and float(dip_only_max_distance) <= 0.0:
        raise ValueError("dip_only_max_distance は 0 より大きくしてください。")
    if not dip_only_attitudes:
        return []

    pts = np.asarray(boundary_xy, dtype=np.float64)[:, :2] if len(boundary_xy) else np.empty((0, 2))
    max_dist = float(dip_only_max_distance) if dip_only_max_distance is not None else None
    result = []
    for entry in dip_only_attitudes:
        x, y, strike, dip = _extract_xy_attitude(entry)
        if strike is None or dip is None:
            continue
        gx, gy = gradient(float(strike), float(dip))
        if weight == 0.0:
            continue
        if max_dist is not None and len(pts) > 0:
            dists = np.hypot(pts[:, 0] - x, pts[:, 1] - y)
            if float(dists.min()) > max_dist:
                continue
        result.append((x, y, gx, gy, weight, float(strike), float(dip)))
    return result


def outcrops_xy(outcrops):
    """Return the (N, 2) horizontal positions of outcrop tuples."""
    return np.array([[o[0], o[1]] for o in outcrops], dtype=np.float64)


def fit_hermite_rbf(
    outcrops,
    sigma=SIGMA_DEFAULT,
    regularization=1.0e-8,
    dip_only_attitudes=None,
    dip_only_weight=0.5,
    dip_only_max_distance=None,
):
    """Fit a Gaussian RBF matching elevation and gradient, plus a linear trend.

    Boundary ``outcrops`` provide position ``(x, y, z)`` and optional attitude
    ``(strike_deg, dip_deg)``; ``dip_only_attitudes`` add gradient-only constraints
    with weight ``dip_only_weight`` (default 0.5) and optional ``dip_only_max_distance``.

    Returns:
        callable: ``evaluate(x, y) -> z``.
    """
    if not outcrops:
        raise ValueError("露頭が 1 点以上必要です。")
    if sigma <= 0:
        raise ValueError("rbf_sigma は 0 より大きくしてください。")
    xy_p = outcrops_xy(outcrops)
    check_no_duplicates(xy_p)

    grad_items = []
    for o in outcrops:
        if len(o) >= 5 and o[3] is not None and o[4] is not None:
            gx, gy = gradient(float(o[3]), float(o[4]))
            grad_items.append((float(o[0]), float(o[1]), gx, gy, 1.0))
    for x, y, gx, gy, w, _, _ in filter_dip_only_constraints(
        xy_p, dip_only_attitudes, dip_only_weight, dip_only_max_distance
    ):
        grad_items.append((x, y, gx, gy, w))

    n_p = len(outcrops)
    n_g = len(grad_items)
    xy_g = np.array([[g[0], g[1]] for g in grad_items], dtype=np.float64) if n_g else np.empty((0, 2))
    all_xy = np.vstack([xy_p, xy_g]) if n_g else xy_p
    center = xy_p.mean(axis=0)
    dist = np.sqrt(((all_xy[:, None, :] - all_xy[None, :, :]) ** 2).sum(axis=2))
    pos_dists = dist[dist > 0]
    scale = float(np.median(pos_dists)) if len(pos_dists) > 0 else 1000.0

    p = (xy_p - center) / scale
    q = (xy_g - center) / scale if n_g else np.empty((0, 2), dtype=np.float64)
    z = np.array([o[2] for o in outcrops], dtype=np.float64)
    z_mean = z.mean()

    s2 = float(sigma) ** 2
    dx_pp = p[:, None, 0] - p[None, :, 0]
    dy_pp = p[:, None, 1] - p[None, :, 1]
    k_zz = np.exp(-(dx_pp**2 + dy_pp**2) / (2 * s2))

    if n_g > 0:
        grad_vec = np.array([[g[2], g[3]] for g in grad_items], dtype=np.float64) * scale
        rhs = np.concatenate([z - z_mean, grad_vec[:, 0], grad_vec[:, 1]])

        dx_pg = p[:, None, 0] - q[None, :, 0]
        dy_pg = p[:, None, 1] - q[None, :, 1]
        phi_pg = np.exp(-(dx_pg**2 + dy_pg**2) / (2 * s2))
        k_zx = dx_pg / s2 * phi_pg
        k_zy = dy_pg / s2 * phi_pg

        dx_gg = q[:, None, 0] - q[None, :, 0]
        dy_gg = q[:, None, 1] - q[None, :, 1]
        phi_gg = np.exp(-(dx_gg**2 + dy_gg**2) / (2 * s2))
        k_xx = (1 / s2 - dx_gg**2 / s2**2) * phi_gg
        k_yy = (1 / s2 - dy_gg**2 / s2**2) * phi_gg
        k_xy = -dx_gg * dy_gg / s2**2 * phi_gg

        kernel = np.block(
            [
                [k_zz, k_zx, k_zy],
                [-k_zx.T, k_xx, k_xy],
                [-k_zy.T, k_xy, k_yy],
            ]
        )
        ones_p, ones_g = np.ones(n_p), np.ones(n_g)
        zeros_p, zeros_g = np.zeros(n_p), np.zeros(n_g)
        poly = np.vstack(
            [
                np.column_stack([ones_p, p[:, 0], p[:, 1]]),
                np.column_stack([zeros_g, ones_g, zeros_g]),
                np.column_stack([zeros_g, zeros_g, ones_g]),
            ]
        )
        g_regs = np.array(
            [
                regularization
                if g[4] >= 1.0
                else max(regularization, 1.0e-3 * (1.0 - g[4]) / max(g[4], 1.0e-6))
                for g in grad_items
            ],
            dtype=np.float64,
        )
        reg_diag = np.concatenate([np.full(n_p, regularization), g_regs, g_regs])
    else:
        rhs = z - z_mean
        kernel = k_zz
        poly = np.column_stack([np.ones(n_p), p[:, 0], p[:, 1]])
        reg_diag = np.full(n_p, regularization)

    reg_kernel = kernel + np.diag(reg_diag)
    system = np.block([[reg_kernel, poly], [poly.T, np.zeros((3, 3))]])
    full_rhs = np.concatenate([rhs, np.zeros(3)])
    solution = np.linalg.lstsq(system, full_rhs, rcond=None)[0]
    m_size = n_p + 2 * n_g
    weights, trend = solution[:m_size], solution[m_size:]

    residual = np.abs(reg_kernel @ weights + poly @ trend - rhs).max()
    if residual > 1.0e-3 * max(1.0, np.abs(rhs).max()):
        raise ValueError(
            "補間の解が不安定です。滑らかさ (sigma) を小さくするか、近接した露頭を整理してください。"
        )

    def evaluate(x, y):
        px = (np.asarray(x, dtype=np.float64) - center[0]) / scale
        py = (np.asarray(y, dtype=np.float64) - center[1]) / scale
        out = z_mean + trend[0] + trend[1] * px + trend[2] * py
        # One point at a time: memory stays at a few grids regardless of N.
        for i in range(n_p):
            ex, ey = px - p[i, 0], py - p[i, 1]
            out = out + weights[i] * np.exp(-(ex**2 + ey**2) / (2 * s2))
        for j in range(n_g):
            ex, ey = px - q[j, 0], py - q[j, 1]
            bell = np.exp(-(ex**2 + ey**2) / (2 * s2))
            out = out + bell * (weights[n_p + j] * ex + weights[n_p + n_g + j] * ey) / s2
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
