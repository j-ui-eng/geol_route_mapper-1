# -*- coding: utf-8 -*-
"""Cross-section profile drawing and CSV export (no Qt dependency)."""

import csv

import numpy as np

# Japanese-capable fonts tried in order; matplotlib falls back to its default.
JP_FONT_CANDIDATES = [
    "Yu Gothic",
    "Meiryo",
    "MS Gothic",
    "Hiragino Sans",
    "Noto Sans CJK JP",
    "IPAexGothic",
    "DejaVu Sans",
]

TERRAIN_COLOR = "#5C4033"
STRATUM_COLOR = "#D32F2F"
SHADE_COLOR = "#E8D5B5"

CSV_COLUMNS = ("distance", "x", "y", "z_terrain", "z_stratum", "delta_z")
# CSV header -> key in the profile dict (``extract_cross_section_profile``).
_PROFILE_KEYS = {"distance": "distances"}


def _jp_font_families():
    """Installed fonts from ``JP_FONT_CANDIDATES``, as explicit family names.

    Explicit names are resolved when the figure is drawn, unlike the generic
    ``sans-serif`` alias, which would follow the global rcParams at draw time.
    """
    from matplotlib import font_manager

    installed = {f.name for f in font_manager.fontManager.ttflist}
    families = [name for name in JP_FONT_CANDIDATES if name in installed]
    return families or ["DejaVu Sans"]


def write_profile_csv(profile, csv_path):
    """Write a profile dict from ``extract_cross_section_profile`` to a CSV file.

    Columns: distance, x, y, z_terrain, z_stratum, delta_z (empty for NaN).
    The file is UTF-8 without BOM and uses LF line endings.

    Returns:
        int: Number of data rows written.
    """
    columns = [
        np.asarray(profile[_PROFILE_KEYS.get(name, name)], dtype="float64")
        for name in CSV_COLUMNS
    ]
    rows = 0
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for values in zip(*columns):
            writer.writerow(["" if np.isnan(v) else f"{v:.4f}" for v in values])
            rows += 1
    return rows


def draw_profile(ax, profile, title="", outcrops=(), exaggeration=None):
    """Draw terrain and stratum elevation along a section line on ``ax``.

    The terrain-above-stratum interval is shaded, and each DeltaZ = 0 crossing
    (stratum outcrop) is marked and labelled with its distance.

    ``outcrops`` come from ``section_projection.project_outcrops``.
    ``exaggeration`` fixes the vertical to horizontal scale; None fills the figure.
    """
    from matplotlib.text import Text

    d = np.asarray(profile["distances"], dtype="float64")
    zt = np.asarray(profile["z_terrain"], dtype="float64")
    zs = np.asarray(profile["z_stratum"], dtype="float64")

    ax.fill_between(d, zt, zs, where=zt >= zs, color=SHADE_COLOR, alpha=0.6, label="地表と地層の間")
    ax.plot(d, zt, color=TERRAIN_COLOR, linewidth=1.8, label="地表")
    ax.plot(d, zs, color=STRATUM_COLOR, linewidth=1.6, linestyle="--", label="地層面")

    crossings = profile.get("zero_crossings") or []
    if crossings:
        ax.plot(
            [c["distance"] for c in crossings],
            [c["z_terrain"] for c in crossings],
            linestyle="none",
            marker="o",
            markersize=7,
            markerfacecolor="#FFFFFF",
            markeredgecolor=STRATUM_COLOR,
            markeredgewidth=1.8,
            label="境界（ΔZ=0）",
        )
        for c in crossings:
            ax.annotate(
                f"{c['distance']:.0f} m",
                (c["distance"], c["z_terrain"]),
                textcoords="offset points",
                xytext=(0, 9),
                ha="center",
                fontsize=8,
                color=STRATUM_COLOR,
            )

    half = 0.03 * (d[-1] - d[0])
    for index, item in enumerate(outcrops):
        x, z = item["distance"], item["z"]
        ax.plot([x], [z], "ko", markersize=5, label="投影した露頭" if index == 0 else None)
        if item["apparent"] is not None:
            drop = half * np.tan(np.radians(item["apparent"]))
            ax.plot([x - half, x + half], [z + drop, z - drop], color="#000000", linewidth=2.0)
        ax.annotate(
            f"{item['number']} ({item['offset']:.0f} m)",
            (x, z),
            textcoords="offset points",
            xytext=(0, -13),
            ha="center",
            fontsize=8,
        )
    for distance in (profile.get("vertex_distances") or [])[1:-1]:
        ax.axvline(distance, color="#888888", linewidth=0.8, linestyle=":")
    if exaggeration:
        ax.set_aspect(exaggeration, adjustable="datalim")

    ax.set_xlabel("測線に沿った距離 (m)")
    ax.set_ylabel("標高 (m)")
    if title:
        ax.set_title(title)
    ax.grid(True, linewidth=0.4, alpha=0.5)
    ax.legend(loc="best", fontsize=8)

    # rcParams are not captured when a Text is created (the generic "sans-serif"
    # alias is resolved at draw time), so set the family on each text explicitly.
    families = _jp_font_families()
    for text in ax.figure.findobj(Text):
        text.set_fontfamily(families)
    return ax
