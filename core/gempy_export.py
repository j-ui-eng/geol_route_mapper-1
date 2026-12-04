# -*- coding: utf-8 -*-
"""Write outcrops as the two CSV files GemPy reads.

Column names follow the GemPy tutorial data: surface points ``X,Y,Z,formation``
and orientations ``X,Y,Z,azimuth,dip,polarity,formation``. Azimuth is the dip
direction. Polarity is 1; overturned beds must be edited by hand.
"""

import csv
import os


def write_gempy_csv(outcrops, folder, formation, stem="gempy"):
    """Write ``(x, y, z, strike, dip)`` outcrops; strikes are grid RHR or None.

    Returns:
        tuple[str, str, int]: Point file, orientation file, orientation count.
    """
    if not outcrops:
        raise ValueError("書き出す露頭がありません。")
    formation = formation.strip()
    if not formation:
        raise ValueError("地層名を入力してください。")
    points_path = os.path.join(folder, f"{stem}_surface_points.csv")
    orientations_path = os.path.join(folder, f"{stem}_orientations.csv")
    measured = [o for o in outcrops if o[3] is not None]

    def write(path, header, rows):
        # "x" refuses to overwrite an earlier export.
        with open(path, "x", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)

    write(
        points_path,
        ("X", "Y", "Z", "formation"),
        [(f"{x:.3f}", f"{y:.3f}", f"{z:.3f}", formation) for x, y, z, _, _ in outcrops],
    )
    write(
        orientations_path,
        ("X", "Y", "Z", "azimuth", "dip", "polarity", "formation"),
        [
            (f"{x:.3f}", f"{y:.3f}", f"{z:.3f}", f"{(s + 90.0) % 360.0:.2f}", f"{d:.2f}", 1, formation)
            for x, y, z, s, d in measured
        ],
    )
    return points_path, orientations_path, len(measured)
