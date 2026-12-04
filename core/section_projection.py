# -*- coding: utf-8 -*-
"""Put outcrops near a section line onto the section, with their apparent dip."""

import math


def apparent_dip(strike, dip, azimuth):
    """Apparent dip along ``azimuth`` (RHR attitude); positive goes down that way."""
    return math.degrees(
        math.atan(math.tan(math.radians(dip)) * math.cos(math.radians(azimuth - strike - 90.0)))
    )


def project_outcrops(outcrops, start, end, buffer):
    """Outcrops within ``buffer`` metres of the segment ``start``-``end``.

    Args:
        outcrops: ``(x, y, z, strike, dip)`` with grid strikes; strike may be None.

    Returns:
        list[dict]: ``number``, ``distance``, ``offset``, ``z``, ``apparent``.
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if not length:
        return []
    ux, uy = dx / length, dy / length
    azimuth = math.degrees(math.atan2(dx, dy))
    result = []
    for number, (x, y, z, strike, dip) in enumerate(outcrops, start=1):
        along = (x - start[0]) * ux + (y - start[1]) * uy
        offset = abs((x - start[0]) * uy - (y - start[1]) * ux)
        if 0.0 <= along <= length and offset <= buffer:
            result.append(
                {
                    "number": number,
                    "distance": along,
                    "offset": offset,
                    "z": z,
                    "apparent": None if strike is None else apparent_dip(strike, dip, azimuth),
                }
            )
    return result


def project_outcrops_on_path(outcrops, vertices, buffer):
    """``project_outcrops`` onto the nearest segment of a polyline."""
    best, start = {}, 0.0
    for a, b in zip(vertices, vertices[1:]):
        for item in project_outcrops(outcrops, a, b, buffer):
            item["distance"] += start
            known = best.get(item["number"])
            if known is None or item["offset"] < known["offset"]:
                best[item["number"]] = item
        start += math.hypot(b[0] - a[0], b[1] - a[1])
    return [best[number] for number in sorted(best)]
