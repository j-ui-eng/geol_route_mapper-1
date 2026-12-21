# -*- coding: utf-8 -*-
"""North mark of a print page: true north, magnetic north and the declination.

Pure functions (no QGIS). Angles are degrees clockwise from the top of the page,
which is grid north of the map CRS. They follow ``azimuth.azimuth_correction``:
true north lies at ``+convergence`` and magnetic north at ``convergence - declination_west``
(west declination is positive and turns magnetic north anticlockwise, to the left).
"""

import base64
import math

_VIEW = 100.0
_BASE = (50.0, 80.0)  # where both arrows start
_TN_LENGTH, _MN_LENGTH = 54.0, 42.0
_LABEL_GAP = 9.0
_FONT = 14
_ZERO = 0.05  # |declination| below this (deg) prints as 0 and draws no magnetic arrow


def mark_angles(declination_west_deg, convergence_deg=0.0):
    """``(true_north_deg, magnetic_north_deg)``, clockwise from the page top."""
    return float(convergence_deg), float(convergence_deg) - float(declination_west_deg)


def format_declination(declination_west_deg):
    """``W 7.5°``, ``E 3.0°`` or ``0°``."""
    value = float(declination_west_deg)
    if abs(value) < _ZERO:
        return "0°"
    return f"{'W' if value > 0 else 'E'} {abs(value):.1f}°"


def declination_phrase(declination_west_deg):
    """``西 7.5°``, ``東 3.0°`` or ``0°`` for the Tab 3 note."""
    value = float(declination_west_deg)
    if abs(value) < _ZERO:
        return "0°"
    return f"{'西' if value > 0 else '東'} {abs(value):.1f}°"


def _tip(angle, length):
    rad = math.radians(angle)
    return _BASE[0] + length * math.sin(rad), _BASE[1] - length * math.cos(rad)


def _text(x, y, size, content, anchor="middle"):
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}" '
        f'font-family="sans-serif" fill="#000000" stroke="none">{content}</text>'
    )


def _arrow(angle, length, half_side=0):
    """An arrow from the base; ``half_side`` -1 or +1 draws only the left or right barb."""
    head_y = _BASE[1] - length
    barbs = {-1: [(-6, 10)], 1: [(6, 10)], 0: [(-6, 10), (6, 10)]}[half_side]
    path = "".join(f"M50 {head_y:.1f} L{50 + dx} {head_y + dy:.1f} " for dx, dy in barbs)
    return (
        f'<g transform="rotate({angle:.2f} {_BASE[0]} {_BASE[1]})">'
        f'<line x1="50" y1="{_BASE[1]}" x2="50" y2="{head_y:.1f}"/><path d="{path.strip()}"/></g>'
    )


def north_mark_svg(declination_west_deg, convergence_deg=0.0):
    """Line-art SVG: a thin true-north arrow, a magnetic half arrow, the declination."""
    true_deg, magnetic_deg = mark_angles(declination_west_deg, convergence_deg)
    shows_magnetic = abs(float(declination_west_deg)) >= _ZERO
    parts = [_arrow(true_deg, _TN_LENGTH)]
    tx, ty = _tip(true_deg, _TN_LENGTH)
    if shows_magnetic:  # TN to the right of its tip, MN to the left of its own, so they never touch
        mx, my = _tip(magnetic_deg, _MN_LENGTH)
        side = -1 if magnetic_deg < true_deg else 1
        parts.append(_arrow(magnetic_deg, _MN_LENGTH, side))
        texts = [
            _text(tx - 5 * side, ty + 5, _FONT, "TN", "end" if side > 0 else "start"),
            _text(mx + 5 * side, my + 5, _FONT, "MN", "start" if side > 0 else "end"),
        ]
    else:
        texts = [_text(tx, ty - _LABEL_GAP + 4, _FONT, "N")]
    texts.append(_text(50, 98, _FONT, format_declination(declination_west_deg)))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_VIEW:.0f} {_VIEW:.0f}" '
        f'width="{_VIEW:.0f}" height="{_VIEW:.0f}">'
        '<g stroke="#000000" stroke-width="1.6" fill="none" stroke-linecap="round" '
        'stroke-linejoin="round">' + "".join(parts) + "</g>" + "".join(texts) + "</svg>"
    )


def svg_picture_path(svg):
    """A ``base64:`` picture path QGIS reads without a file (the layout stays self-contained)."""
    return "base64:" + base64.b64encode(svg.encode("utf-8")).decode("ascii")
