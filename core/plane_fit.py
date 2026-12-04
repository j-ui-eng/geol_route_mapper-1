# -*- coding: utf-8 -*-
"""Best-fit plane through surveyed points, and equal-area stereonet coordinates."""

import math

import numpy as np


def fit_plane(points):
    """Attitude of the plane that best fits ``(x, y, z)`` points.

    Returns:
        dict: ``strike`` (RHR, grid north), ``dip``, ``rms`` (distance of the
        points from the plane) and ``planarity`` (how well the points spread in
        two directions, 0 = a line, 1 = even).
    """
    pts = np.asarray(points, dtype=float)
    if pts.ndim != 2 or len(pts) < 3:
        raise ValueError("平面を求めるには 3 点以上が必要です。")
    centered = pts[:, :3] - pts[:, :3].mean(axis=0)
    _, singular, axes = np.linalg.svd(centered, full_matrices=False)
    if singular[0] <= 0 or singular[1] < 1.0e-3 * singular[0]:
        raise ValueError("点が一直線に並んでいるため、面が決まりません。")
    normal = axes[2]
    if normal[2] < 0:
        normal = -normal
    dip = math.degrees(math.acos(min(1.0, float(normal[2]))))
    # The upward normal leans toward the dip direction.
    direction = math.degrees(math.atan2(normal[0], normal[1])) % 360.0
    return {
        "strike": (direction - 90.0) % 360.0,
        "dip": dip,
        "rms": float(singular[2] / math.sqrt(len(pts))),
        "planarity": float(singular[1] / singular[0]),
    }


def _equal_area(azimuth, plunge):
    """Lower-hemisphere Schmidt net position (x east, y north, radius 1) of a line."""
    radius = math.sqrt(2.0) * np.sin((math.pi / 2.0 - plunge) / 2.0)
    return radius * np.sin(azimuth), radius * np.cos(azimuth)


def great_circle(strike, dip, samples=181):
    """``(x, y)`` arrays of a plane's great circle."""
    rake = np.linspace(0.0, math.pi, samples)
    s, d = math.radians(strike), math.radians(dip)
    along = np.array([math.sin(s), math.cos(s), 0.0])
    down = np.array(
        [math.cos(s) * math.cos(d), -math.sin(s) * math.cos(d), -math.sin(d)]
    )
    lines = np.cos(rake)[:, None] * along + np.sin(rake)[:, None] * down
    azimuth = np.arctan2(lines[:, 0], lines[:, 1])
    plunge = np.arcsin(np.clip(-lines[:, 2], 0.0, 1.0))
    return _equal_area(azimuth, plunge)


def pole(strike, dip):
    """``(x, y)`` of the pole to a plane."""
    x, y = _equal_area(math.radians(strike - 90.0), math.radians(90.0 - dip))
    return float(x), float(y)


def draw_stereonet(ax, planes, fitted=None):
    """Great circles and poles of ``(strike, dip)`` planes; ``fitted`` is dashed."""
    around = np.linspace(0.0, 2.0 * math.pi, 361)
    ax.plot(np.sin(around), np.cos(around), color="#000000", linewidth=1.0)
    ax.plot([0, 0], [1.0, 1.05], color="#000000")
    ax.text(0, 1.08, "N", ha="center")
    ax.plot([0], [0], "+", color="#000000")
    for number, (strike, dip) in enumerate(planes, start=1):
        ax.plot(*great_circle(strike, dip), color="#555555", linewidth=0.9)
        x, y = pole(strike, dip)
        ax.plot([x], [y], "o", color="#000000", markersize=4)
        ax.annotate(str(number), (x, y), textcoords="offset points", xytext=(4, 2), fontsize=8)
    if fitted is not None:
        ax.plot(*great_circle(*fitted), color="#D32F2F", linewidth=1.6, linestyle="--")
        x, y = pole(*fitted)
        ax.plot([x], [y], "s", color="#D32F2F")
    ax.set_aspect("equal")
    ax.axis("off")
    return ax
