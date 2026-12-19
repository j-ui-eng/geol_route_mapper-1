# -*- coding: utf-8 -*-
"""Attitude notations: Japanese quadrant style, signed-dip style, and RHR.

These functions only convert notation. Magnetic declination and grid convergence are
applied later by `azimuth.azimuth_correction` (declination box in the panel; 0 for a
corrected clinometer).
"""

import math
import re
import unicodedata

CONVENTION_RHR = "rhr"
CONVENTION_SIGNED = "signed"
CONVENTION_JAPANESE = "japanese"

_DIRECTIONS = {"N": (0.0, 1.0), "E": (1.0, 0.0), "S": (0.0, -1.0), "W": (-1.0, 0.0)}
_STRIKE = r"(?:N-?S|E-?W|N\d+(?:\.\d+)?[EW])"
_PATTERN = re.compile(
    rf"^(?P<strike>{_STRIKE})?[,/・、]?(?P<dip>\d+(?:\.\d+)?)?(?P<dir>[NS]?[EW]?)$"
)


def _normalise(text):
    text = unicodedata.normalize("NFKC", str(text)).upper()
    return re.sub(r"[\s°゜º˚]", "", text).replace("−", "-")


def parse_japanese_attitude(text):
    """Parse e.g. ``N30E 50W`` into RHR ``(strike_deg, dip_deg)``.

    ``水平`` or a dip of 0 means a horizontal bed.

    Raises:
        ValueError: If the text is malformed or the dip direction is ambiguous.
    """
    s = _normalise(text)
    if s in ("水平", "HORIZONTAL"):
        return 0.0, 0.0

    match = _PATTERN.match(s)
    if not match or match["strike"] is None or match["dip"] is None:
        raise ValueError(f"走向・傾斜の表記を解釈できません: {text}")

    token = match["strike"].replace("-", "")
    if token == "NS":
        strike = 0.0
    elif token == "EW":
        strike = 90.0
    else:
        angle = float(token[1:-1])
        if angle > 90.0:
            raise ValueError(f"走向の角度は 0〜90° で指定してください: {text}")
        strike = angle if token[-1] == "E" else (360.0 - angle) % 360.0

    dip = float(match["dip"])
    if not 0.0 <= dip < 90.0:
        raise ValueError(f"傾斜は 0 以上 90 未満で指定してください: {text}")
    if dip == 0.0:
        return strike, 0.0

    letters = match["dir"]
    if not letters:
        raise ValueError(f"傾斜の向き (N/E/S/W) がありません: {text}")

    # Every letter must agree with the same one of the two possible dip directions.
    candidates = []
    for candidate in (strike, (strike + 180.0) % 360.0):
        azimuth = math.radians(candidate + 90.0)
        dx, dy = math.sin(azimuth), math.cos(azimuth)
        if all(dx * _DIRECTIONS[c][0] + dy * _DIRECTIONS[c][1] > 1e-9 for c in letters):
            candidates.append(candidate)
    if len(candidates) != 1:
        raise ValueError(f"走向に対して傾斜の向きが決まりません: {text}")
    return candidates[0], dip


def from_signed_dip(strike_deg, dip_deg):
    """Convert strike with signed dip (positive = down to the right) to RHR."""
    strike, dip = float(strike_deg), float(dip_deg)
    if dip < 0.0:
        strike, dip = strike + 180.0, -dip
    return strike % 360.0, dip


def _is_number(text):
    try:
        float(text)
    except (TypeError, ValueError):
        return False
    return True


def parse_attitude(strike_text, dip_text="", convention=None):
    """Parse a strike/dip pair or a single Japanese string into RHR.

    Args:
        strike_text: Strike, or the whole Japanese attitude.
        dip_text: Dip, may be empty when ``strike_text`` holds both.
        convention: One of the ``CONVENTION_*`` values. ``None`` treats two
            numbers as RHR and anything else as Japanese notation.
    """
    first = unicodedata.normalize("NFKC", str(strike_text)).strip()
    second = unicodedata.normalize("NFKC", str(dip_text)).strip()
    numeric = _is_number(first) and _is_number(second)

    if convention is None:
        convention = CONVENTION_RHR if numeric else CONVENTION_JAPANESE
    if convention == CONVENTION_JAPANESE:
        return parse_japanese_attitude(f"{first} {second}")
    if not numeric:
        raise ValueError(f"走向・傾斜が数値ではありません: {first} / {second}")

    strike, dip = float(first), float(second)
    if not (math.isfinite(strike) and math.isfinite(dip)):
        raise ValueError("走向・傾斜が有限の値ではありません。")
    if convention == CONVENTION_SIGNED:
        if not (-360.0 <= strike <= 360.0 and -90.0 < dip < 90.0):
            raise ValueError(f"符号付き規約の範囲外です: {first} / {second}")
        return from_signed_dip(strike, dip)
    if not (0.0 <= strike <= 360.0 and 0.0 <= dip < 90.0):
        raise ValueError(f"RHR の範囲外です (走向 0–360, 傾斜 0–90 未満): {first} / {second}")
    return strike, dip


def _bearing_letters(azimuth):
    """Quadrant letters of a direction, e.g. 300 -> "NW", 90 -> "E"."""
    radians = math.radians(azimuth)
    north, east = math.cos(radians), math.sin(radians)
    letters = "" if abs(north) < 1e-6 else ("N" if north > 0 else "S")
    return letters + ("" if abs(east) < 1e-6 else ("E" if east > 0 else "W"))


def _line_azimuth(angle, side):
    """Azimuth (0-180) of the strike line written ``N<angle><side>``."""
    return float(angle) if side == "E" else (180.0 - float(angle)) % 180.0


def dip_direction_choices(angle, side):
    """The two possible dip directions of the strike ``N<angle><side>``."""
    line = _line_azimuth(angle, side)
    choices = [_bearing_letters(line + 90.0), _bearing_letters(line - 90.0)]
    return sorted(choices, key=lambda text: ("E" not in text, "N" not in text))


def rhr_from_parts(angle, side, direction):
    """RHR strike for strike ``N<angle><side>`` dipping towards ``direction``."""
    line = _line_azimuth(angle, side)
    for strike in (line, line + 180.0):
        if _bearing_letters(strike + 90.0) == direction:
            return strike % 360.0
    raise ValueError(f"走向に対して傾斜の向きが決まりません: {direction}")


def parts_from_rhr(strike):
    """``(angle, side, dip direction)`` for an RHR strike."""
    strike = round(float(strike), 1) % 360.0  # the precision that is written
    line = round(strike % 180.0, 6) % 180.0
    angle, side = (line, "E") if line <= 90.0 else (180.0 - line, "W")
    return angle, side, _bearing_letters(strike + 90.0)



def format_japanese(strike, dip):
    """``("N30E", "50NW")`` for an RHR attitude."""
    angle, side, direction = parts_from_rhr(strike)
    angle = round(angle, 1)
    text = {0.0: "NS", 90.0: "EW"}.get(angle, f"N{angle:g}{side}")
    return text, f"{round(dip, 1):g}{direction if dip else ''}"
