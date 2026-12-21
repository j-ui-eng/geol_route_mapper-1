# -*- coding: utf-8 -*-
"""Smoothed bedding field and the surface that follows it from boundary points.

Every reading becomes an upward unit normal; normals are averaged with Gaussian
distance weights and a pull to the regional mean (never the angles), and the result
gives a local gradient
``(dz/dx, dz/dy) = (-nx/nz, -ny/nz)``. The surface at a point is the elevation of a
boundary point plus the integral of that gradient along the straight line from the
boundary point to it. With several boundary points the integrals are blended by
inverse squared distance, so the surface passes through every one of them.

Limit: the gradient field of averaged readings is not conservative, so the integral
depends on the path. Straight paths are used, and the result is exact for uniform
readings and approximate for strongly bent ones. A larger smoothing radius and pull
make the field closer to conservative, so the path error shrinks too.
"""

import math
from dataclasses import dataclass

import numpy as np

from .boundary_rows import KIND, KIND_ATTITUDE, KIND_BOUNDARY, LABEL, TABLE_ROW, X, Y, Z, split_label
from .errors import ModelInputError
from .structure_modeler import strike_dip_to_normal

INTEGRATION_STEPS = 24
MIN_MEAN_LENGTH = 0.2  # below this the readings cancel out (opposing steep dips)
MIN_KERNEL_SUM = 0.05  # where the readings' total weight is smaller, the mean pull decides
MAX_SLOPE_DEG = 85.0
RADIUS_FLOOR_M = 1.0
ANCHOR_EPS_M = 1.0e-6
NEAR_M = 0.5  # a reading this close to the surface is neither above nor below
CHUNK = 8192

DEFAULT_SMOOTHNESS = "standard"
# preset: (label shown to the person, radius L in median nearest-neighbour distances,
# pull lambda towards the regional mean normal). ``almost_planar``: one plane for all.
SMOOTHNESS = {
    "local": ("局所", 0.6, 0.05),
    "standard": ("標準", 1.2, 0.30),
    "smooth": ("平滑", 2.5, 1.00),
    "almost_planar": ("ほぼ平面", None, None),
}


def check_smoothness(name):
    """The preset name itself; ValueError (Japanese) when it is not one of the four."""
    if name not in SMOOTHNESS:
        raise ValueError(f"smoothness は {list(SMOOTHNESS)} のどれかです（入力値: {name}）。")
    return name


def nn_distance(xy):
    """Median distance from each reading to its nearest neighbour (0 for one reading)."""
    xy = np.asarray(xy, dtype=np.float64)
    if len(xy) < 2:
        return 0.0
    spacing = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    np.fill_diagonal(spacing, np.inf)
    return float(np.median(spacing.min(axis=1)))


def normal_to_strike_dip(normal):
    """RHR strike and dip (degrees) of an upward normal."""
    nx, ny, nz = normal
    strike = (math.degrees(math.atan2(nx, ny)) - 90.0) % 360.0
    return strike, math.degrees(math.atan2(math.hypot(nx, ny), nz))


class AttitudeField:
    """Bedding normals smoothed in space, as a gradient field.

    The local normal is ``unit(sum(W_j n_j) + lambda n0)`` with ``W_j = w_j K(r_j)``:
    ``K`` is a Gaussian of radius ``L``, ``w_j`` an optional weight per reading, and
    ``n0`` the weighted mean normal of all readings. Far from every reading the pull
    to ``n0`` wins, and uniform readings give exactly their plane for any setting.
    """

    def __init__(self, readings, smoothness=DEFAULT_SMOOTHNESS, weights=None):
        """``readings``: ``(x, y, strike_deg, dip_deg)`` tuples, at least one."""
        readings = list(readings)
        if not readings:
            raise ModelInputError(
                "参考にする姿勢がありません。",
                "走向・傾斜のある露頭と、参考にする区分を選んでください。",
            )
        _, ratio, pull = SMOOTHNESS[check_smoothness(smoothness)]
        self.xy = np.array([[r[0], r[1]] for r in readings], dtype=np.float64)
        self.normals = np.array(
            [strike_dip_to_normal(float(r[2]), float(r[3])) for r in readings], dtype=np.float64
        )
        self.weights = np.ones(len(readings)) if weights is None else np.asarray(weights, dtype=np.float64)
        self.nn_distance = nn_distance(self.xy)
        self.radius = None if ratio is None else max(ratio * self.nn_distance, RADIUS_FLOOR_M)
        self.pull = pull
        total = self.weights @ self.normals
        self.mean_length = float(np.linalg.norm(total) / self.weights.sum())
        if self.mean_length < MIN_MEAN_LENGTH:
            raise ModelInputError(
                "参考にした姿勢が互いに打ち消し合い、平均の向きを決められません（対立する急傾斜の混在）。",
                "別構造の姿勢を「参考にする姿勢」から外すか、走向・傾斜を確認してください。",
            )
        self.mean_normal = total / np.linalg.norm(total)
        self.min_length = math.inf
        self.clamped = 0

    def unit_normal(self, x, y, check=False):
        """Smoothed unit normals at the points, shape ``(M, 3)``.

        With ``check`` the resultant length is tested where the readings carry weight.
        """
        x = np.atleast_1d(np.asarray(x, dtype=np.float64))
        y = np.atleast_1d(np.asarray(y, dtype=np.float64))
        if self.radius is None:
            return np.tile(self.mean_normal, (len(x), 1))
        d2 = (x[:, None] - self.xy[None, :, 0]) ** 2 + (y[:, None] - self.xy[None, :, 1]) ** 2
        weight = self.weights[None, :] * np.exp(-d2 / (2.0 * self.radius**2))
        total = weight @ self.normals
        total_weight = weight.sum(axis=1)
        if check:
            heavy = total_weight >= MIN_KERNEL_SUM
            if heavy.any():
                resultant = np.linalg.norm(total[heavy], axis=1) / total_weight[heavy]
                self.min_length = min(self.min_length, float(resultant.min()))
                if self.min_length < MIN_MEAN_LENGTH:
                    raise ModelInputError(
                        "近くの姿勢が互いに打ち消し合い、その場所の向きを決められません（対立する急傾斜の混在）。",
                        "別構造の姿勢を「参考にする姿勢」から外すか、走向・傾斜を確認してください。",
                    )
        pulled = total + self.pull * self.mean_normal[None, :]
        return pulled / np.linalg.norm(pulled, axis=1, keepdims=True)

    def gradient(self, x, y):
        """``(dz/dx, dz/dy)`` at the points; slopes beyond 85° are cut back and counted."""
        unit = self.unit_normal(x, y, check=True)
        slope = np.hypot(unit[:, 0], unit[:, 1]) / unit[:, 2]
        limit = math.tan(math.radians(MAX_SLOPE_DEG))
        over = slope > limit
        self.clamped += int(over.sum())
        scale = np.where(over, limit / np.maximum(slope, 1e-12), 1.0)
        return -unit[:, 0] / unit[:, 2] * scale, -unit[:, 1] / unit[:, 2] * scale

    def warnings(self):
        """Japanese notes about what the guards did."""
        if not self.clamped:
            return []
        return [
            f"局所傾斜が {MAX_SLOPE_DEG:.0f}° を超える箇所が {self.clamped} 地点あり、"
            f"{MAX_SLOPE_DEG:.0f}° に抑えて計算しました。急傾斜の姿勢を確認してください。"
        ]


# --- robust weights: leave-one-out residuals and Huber IRLS ----------------------------
MIN_READINGS_FOR_DAMPING = 4  # with fewer, no reading can be told apart as the odd one
SIGMA_FLOOR_DEG = 8.0
MEDIAN_TO_SIGMA = 0.849  # 1 / sqrt(2 ln 2): Rayleigh median to scale
HUBER_K = 1.5  # in sigma
FLAG_SIGMA = 2.5
FLAG_FLOOR_DEG = 25.0
DIRECTION_VECTOR_DEG = 120.0  # far apart as vectors ...
DIRECTION_AXIS_DEG = 25.0  # ... but nearly the same plane: the dip direction was reversed
MAX_IRLS = 5
WEIGHT_TOLERANCE = 0.01


def _angles(normal, predicted):
    """Angle between two unit normals as vectors and as axes (a plane has no up/down)."""
    dot = float(np.clip(np.dot(normal, predicted), -1.0, 1.0))
    return math.degrees(math.acos(dot)), math.degrees(math.acos(abs(dot)))


def loo_angles(readings, smoothness, weights):
    """Leave-one-out angles ``(vector, axis)`` in degrees for every reading.

    Reading ``i`` is compared with the field built from all the others, regional mean
    included, so an odd reading cannot hide in its own prediction.
    """
    result = []
    for i, reading in enumerate(readings):
        others = [r for k, r in enumerate(readings) if k != i]
        field = AttitudeField(others, smoothness, np.delete(weights, i))
        predicted = field.unit_normal([reading[0]], [reading[1]])[0]
        result.append(_angles(strike_dip_to_normal(float(reading[2]), float(reading[3])), predicted))
    return np.array(result, dtype=np.float64).reshape(-1, 2)


@dataclass
class RobustFit:
    """Weights per reading and the leave-one-out angles they came from.

    ``weights`` = ``base_weights`` (prior, by kind of reading) x the Huber weight.
    """

    weights: np.ndarray
    base_weights: np.ndarray
    vector_deg: object  # None when there is a single reading
    axis_deg: object
    sigma_deg: float
    k_deg: float
    flag_deg: float
    suppress: bool  # was damping asked for
    damped: bool  # was it done (needs enough readings)
    iterations: int


def _scales(vector_deg):
    """Scale, Huber limit and flag limit (deg); the scale sits on its floor for few readings.

    With under 4 readings the median is itself pulled by the odd one, so only the floor is used.
    """
    median = float(np.median(vector_deg)) if len(vector_deg) >= MIN_READINGS_FOR_DAMPING else 0.0
    sigma = max(MEDIAN_TO_SIGMA * median, SIGMA_FLOOR_DEG)
    return sigma, HUBER_K * sigma, max(FLAG_SIGMA * sigma, FLAG_FLOOR_DEG)


def robust_fit(readings, smoothness=DEFAULT_SMOOTHNESS, suppress=True, base_weights=None):
    """Huber weights (IRLS) from leave-one-out angles; the Huber part is 1 for < 4 readings.

    ``base_weights`` is the prior weight per reading (1 when omitted); the weights used
    by the field are ``base_weights * huber``.
    """
    count = len(readings)
    base = np.ones(count) if base_weights is None else np.asarray(base_weights, dtype=np.float64)
    huber = np.ones(count)
    AttitudeField(readings, smoothness, base)  # the readings must not cancel out
    if count < 2:
        return RobustFit(base * huber, base, None, None, SIGMA_FLOOR_DEG, HUBER_K * SIGMA_FLOOR_DEG,
                         FLAG_FLOOR_DEG, suppress, False, 0)
    damped = suppress and count >= MIN_READINGS_FOR_DAMPING
    iterations = 0
    for _ in range(MAX_IRLS if damped else 0):
        vector = loo_angles(readings, smoothness, base * huber)[:, 0]
        _, k, _ = _scales(vector)
        updated = np.where(vector <= k, 1.0, k / np.maximum(vector, 1e-9))
        iterations += 1
        done = float(np.abs(updated - huber).max()) < WEIGHT_TOLERANCE
        huber = updated
        AttitudeField(readings, smoothness, base * huber)  # checked again with each weighting
        if done:
            break
    weights = base * huber
    angles = loo_angles(readings, smoothness, weights)
    sigma, k, flag = _scales(angles[:, 0])
    return RobustFit(weights, base, angles[:, 0], angles[:, 1], sigma, k, flag, suppress, damped, iterations)


def outlier_report(fit, references):
    """JSON-ready ``outlier_checks``; ``references`` are ``(no, label, x, y, kind)`` per reading.

    ``flag`` is ``"outlier"`` (far from the surrounding readings), ``"direction"`` (far as
    a vector but nearly the same plane: E/W or dip direction probably reversed) or None.
    """
    items = []
    for k, (no, label, x, y, kind) in enumerate(references):
        vector = axis = None
        flag = None
        if fit.vector_deg is not None:
            vector, axis = float(fit.vector_deg[k]), float(fit.axis_deg[k])
            if vector > DIRECTION_VECTOR_DEG and axis < DIRECTION_AXIS_DEG:
                flag = "direction"
            elif vector >= fit.flag_deg:
                flag = "outlier"
        items.append(
            {
                "no": no,
                "label": label,
                "kind": kind,
                "x": x,
                "y": y,
                "theta_loo_deg": None if vector is None else round(vector, 1),
                "theta_axis_deg": None if axis is None else round(axis, 1),
                "type_weight": round(float(fit.base_weights[k]), 3),
                "weight": round(float(fit.weights[k]), 3),
                "flag": flag,
            }
        )
    return {
        "enabled": fit.suppress,
        "damped": fit.damped,
        "readings": len(items),
        "iterations": fit.iterations,
        "sigma_deg": round(fit.sigma_deg, 1),
        "k_deg": round(fit.k_deg, 1),
        "flag_deg": round(fit.flag_deg, 1),
        "items": items,
    }


def outlier_warnings(report):
    """Japanese lines for the flagged readings (empty when none)."""
    flagged = [item for item in report["items"] if item["flag"]]
    lines = []
    for item in flagged:
        is_boundary = item.get("kind") == KIND_BOUNDARY
        where = f"{item['no']} 行目（{item['label']}{'・境界露頭' if is_boundary else ''}）"
        if item["flag"] == "direction":
            lines.append(
                f"{where}の姿勢は、傾斜の向き（E/W など）の記載ミスの可能性があります"
                f"（向きは {item['theta_loo_deg']:.0f}° ずれ、面としては {item['theta_axis_deg']:.0f}° ずれ）。"
            )
        else:
            lines.append(f"{where}の姿勢は、周囲の姿勢から {item['theta_loo_deg']:.0f}° ずれています。")
        if is_boundary:
            lines.append(
                "境界露頭の姿勢のずれは、不整合・侵食面の局所的な凹凸・測定ミスの可能性があります。"
                "境界の向きを優先する場合は「外れ値を抑える」を OFF にして確認できます。"
            )
    if flagged:
        if report["damped"]:
            lines.append("該当の姿勢は重みを下げて計算しました。残すか「使用」を外すかを確認してください。")
        elif report["enabled"]:
            lines.append(
                f"参考姿勢が {MIN_READINGS_FOR_DAMPING - 1} 点以下のため、重みは下げずに計算しました。"
            )
        else:
            lines.append("「外れ値を抑える」が OFF のため、重みは下げずに計算しました。")
    return lines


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


POISSON_NODES = 40  # grid nodes along the longer side of the domain
POISSON_MU = 2500.0  # weight of the anchor constraints (a near-hard constraint)
POISSON_MARGIN = 0.5  # domain padding, as a share of the longer side of the readings' extent

INTEGRATIONS = {"line": "直線積分", "poisson": "Poisson 積分"}
DEFAULT_INTEGRATION = "line"


def check_integration(name):
    """The integration name itself; ValueError (Japanese) when it is unknown."""
    if name not in INTEGRATIONS:
        raise ValueError(f"integration は {list(INTEGRATIONS)} のどれかです（入力値: {name}）。")
    return name


class PoissonSurface:
    """Surface by global least squares on a grid (Poisson integration).

    Minimises ``1/2 sum_edges (s_v - s_u - h g(m_e).e)^2 + mu/2 sum_k (c_k.s - z_k)^2``:
    the grid surface follows the smoothed gradient field everywhere at once, so no path is
    involved. Every residual is a height step in metres. ``c_k`` are bilinear weights at the
    boundary points. The grid depends on the boundary points and the readings only, never on
    where the surface is asked for, so every caller gets the same surface. Inside the grid
    the values are bilinear; outside it the surface continues from the nearest grid point
    along the smoothed gradient there: ``s(clamp) + g(clamp) . (x - clamp)``.
    """

    def __init__(self, anchors, field):
        anchors = [tuple(float(v) for v in a[:3]) for a in anchors]
        self.field = field
        before = field.clamped
        xs = np.concatenate([field.xy[:, 0], [a[0] for a in anchors]])
        ys = np.concatenate([field.xy[:, 1], [a[1] for a in anchors]])
        lo_x, hi_x, lo_y, hi_y = xs.min(), xs.max(), ys.min(), ys.max()
        floor = max(field.radius or 0.0, RADIUS_FLOOR_M)  # a lone reading still gets a domain
        margin = max(POISSON_MARGIN * max(hi_x - lo_x, hi_y - lo_y), floor)
        self.x0, self.y0 = lo_x - margin, lo_y - margin
        extent_x, extent_y = hi_x - lo_x + 2.0 * margin, hi_y - lo_y + 2.0 * margin
        h = self.h = max(extent_x, extent_y) / (POISSON_NODES - 1)
        nx = self.nx = int(math.ceil(extent_x / h - 1e-9)) + 1
        ny = self.ny = int(math.ceil(extent_y / h - 1e-9)) + 1
        index = np.arange(nx * ny).reshape(ny, nx)  # index[i, j]: i along y, j along x
        gx_nodes = self.x0 + h * np.arange(nx)
        gy_nodes = self.y0 + h * np.arange(ny)

        # horizontal edges (u -> v along +x) and vertical edges (along +y)
        hu, hv = index[:, :-1].ravel(), index[:, 1:].ravel()
        hx = np.broadcast_to(gx_nodes[:-1] + 0.5 * h, (ny, nx - 1)).ravel()
        hy = np.broadcast_to(gy_nodes[:, None], (ny, nx - 1)).ravel()
        vu, vv = index[:-1, :].ravel(), index[1:, :].ravel()
        vx = np.broadcast_to(gx_nodes[None, :], (ny - 1, nx)).ravel()
        vy = np.broadcast_to((gy_nodes[:-1] + 0.5 * h)[:, None], (ny - 1, nx)).ravel()
        gxh, _ = field.gradient(hx, hy)
        _, gyv = field.gradient(vx, vy)
        u = np.concatenate([hu, vu])
        v = np.concatenate([hv, vv])
        rhs = h * np.concatenate([gxh, gyv])

        count = nx * ny
        lhs = np.zeros((count, count))
        np.add.at(lhs, (u, u), 1.0)
        np.add.at(lhs, (v, v), 1.0)
        np.add.at(lhs, (u, v), -1.0)
        np.add.at(lhs, (v, u), -1.0)
        b = np.zeros(count)
        np.add.at(b, v, rhs)
        np.add.at(b, u, -rhs)
        for ax, ay, az in anchors:
            fx = float(np.clip((ax - self.x0) / h, 0.0, nx - 1.000001))
            fy = float(np.clip((ay - self.y0) / h, 0.0, ny - 1.000001))
            j, i = int(fx), int(fy)
            tx, ty = fx - j, fy - i
            nodes = [index[i, j], index[i, j + 1], index[i + 1, j], index[i + 1, j + 1]]
            weights = np.array([(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty])
            lhs[np.ix_(nodes, nodes)] += POISSON_MU * np.outer(weights, weights)
            b[nodes] += POISSON_MU * az * weights
        self.values = np.linalg.solve(lhs, b).reshape(ny, nx)
        self.solve_clamped = field.clamped - before  # slope cut-backs met while solving

    def bounds(self):
        """``(x_min, x_max, y_min, y_max)`` of the grid."""
        return (self.x0, self.x0 + (self.nx - 1) * self.h, self.y0, self.y0 + (self.ny - 1) * self.h)

    def __call__(self, x, y):
        """Elevation at the points (flat arrays)."""
        x = np.asarray(x, dtype=np.float64).ravel()
        y = np.asarray(y, dtype=np.float64).ravel()
        x_min, x_max, y_min, y_max = self.bounds()
        cx, cy = np.clip(x, x_min, x_max), np.clip(y, y_min, y_max)
        fx = np.minimum((cx - self.x0) / self.h, self.nx - 1.000001)
        fy = np.minimum((cy - self.y0) / self.h, self.ny - 1.000001)
        j, i = fx.astype(int), fy.astype(int)
        tx, ty = fx - j, fy - i
        grid = self.values
        value = (
            grid[i, j] * (1 - tx) * (1 - ty)
            + grid[i, j + 1] * tx * (1 - ty)
            + grid[i + 1, j] * (1 - tx) * ty
            + grid[i + 1, j + 1] * tx * ty
        )
        outside = (cx != x) | (cy != y)
        if outside.any():
            gx, gy = self.field.gradient(cx[outside], cy[outside])
            value[outside] += gx * (x[outside] - cx[outside]) + gy * (y[outside] - cy[outside])
        return value


def poisson_elevation(anchors, field, x, y):
    """One-off Poisson surface at ``(x, y)`` (see ``PoissonSurface``)."""
    return PoissonSurface(anchors, field)(x, y)


def surface_elevation(integration, anchors, field, x, y):
    """Elevation by the chosen integration (``line`` or ``poisson``), solved afresh."""
    if check_integration(integration) == "poisson":
        return poisson_elevation(anchors, field, x, y)
    return stratum_elevation(anchors, field, x, y)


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
        (row[TABLE_ROW], row)
        for row in rows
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


