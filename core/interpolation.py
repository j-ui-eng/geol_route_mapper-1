# -*- coding: utf-8 -*-
"""Control point validation and the bedding-plane gradient.

Outcrops are ``(x, y, z, strike_deg, dip_deg)`` tuples in RHR, projected metres.
"""

import math

import numpy as np

COLLINEAR_RATIO = 1.0e-3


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








def outcrops_xy(outcrops):
    """Return the (N, 2) horizontal positions of outcrop tuples."""
    return np.array([[o[0], o[1]] for o in outcrops], dtype=np.float64)






