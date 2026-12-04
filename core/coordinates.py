# -*- coding: utf-8 -*-
"""Parse latitude/longitude typed as decimal degrees or degrees-minutes-seconds."""

import re
import unicodedata

_HEMISPHERES = (("北緯", "N"), ("南緯", "S"), ("東経", "E"), ("西経", "W"))
_PROJECTED_HINT = "m 単位の座標を使う場合は「座標の入力」を切り替えてください。"


def _normalise(text):
    s = unicodedata.normalize("NFKC", str(text)).strip().upper()
    for japanese, letter in _HEMISPHERES:
        s = s.replace(japanese, letter)
    return s.replace("−", "-")


def parse_angle(text):
    """Return signed decimal degrees from e.g. ``36.2381`` or ``36°14′17.2″N``.

    Raises:
        ValueError: If the text is not one angle.
    """
    s = _normalise(text)
    sign = 1.0
    letters = re.findall(r"[NSEW]", s)
    if len(letters) > 1:
        raise ValueError(f"緯度・経度を解釈できません: {text}")
    if letters:
        sign = -1.0 if letters[0] in "SW" else 1.0
        s = s.replace(letters[0], "")
    s = s.strip()
    if s.startswith("-"):
        sign, s = -sign, s[1:]
    parts = [p for p in re.split(r"[°º˚度分秒′'’″\"”\s]+", s) if p]
    if not 1 <= len(parts) <= 3 or not all(re.fullmatch(r"\d+(\.\d*)?", p) for p in parts):
        raise ValueError(f"緯度・経度を解釈できません: {text}")
    values = [float(p) for p in parts]
    if any(v >= 60.0 for v in values[1:]):
        raise ValueError(f"分・秒は 60 未満にしてください: {text}")
    return sign * sum(v / 60.0**i for i, v in enumerate(values))


def split_pair(text):
    """Split a pasted ``"緯度, 経度"`` string into two strings, or return None."""
    parts = [p.strip() for p in _normalise(text).split(",")]
    if len(parts) == 2 and all(parts):
        return parts[0], parts[1]
    return None


def parse_latlon(lat_text, lon_text):
    """Return ``(lat, lon)`` in decimal degrees with range checks."""
    lat, lon = parse_angle(lat_text), parse_angle(lon_text)
    if abs(lat) > 90.0 and abs(lon) <= 90.0:
        raise ValueError(f"緯度と経度が逆の可能性があります: {lat_text}, {lon_text}")
    if abs(lat) > 90.0 or abs(lon) > 180.0:
        raise ValueError(f"緯度・経度の範囲外です: {lat_text}, {lon_text}。{_PROJECTED_HINT}")
    return lat, lon
