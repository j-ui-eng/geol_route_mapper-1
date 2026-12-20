# -*- coding: utf-8 -*-
"""One outcrop typed after a map click: parsing, checks, and the values to remember.

No dialogs here. The map-click dialog (``ui/outcrop_entry_dialog.py``) and tests call
these functions; they raise ``ValueError`` with a Japanese message for the person.

The attitude is stored as it was measured. Declination is applied once, at run time
(``azimuth.azimuth_correction``).
"""

import math
import re
import unicodedata

from .attitude import CONVENTION_RHR, parse_attitude, parse_japanese_attitude
from .boundary_rows import KIND_ATTITUDE, KIND_BOUNDARY, KIND_TEXT, infer_kind

_SEPARATORS = re.compile(r"[\s/,、・]+")


def _is_number(text):
    try:
        float(text)
    except ValueError:
        return False
    return True


def parse_attitude_text(text):
    """RHR ``(strike, dip)`` from ``N30E 50W``, ``30/50`` or ``30 50`` (full-width allowed).

    Raises:
        ValueError: If the text is empty or cannot be read.
    """
    clean = unicodedata.normalize("NFKC", str(text)).strip()
    if not clean:
        raise ValueError("走向・傾斜を入力してください。")
    parts = [part for part in _SEPARATORS.split(clean) if part]
    if len(parts) == 2 and all(_is_number(part) for part in parts):
        return parse_attitude(parts[0], parts[1], CONVENTION_RHR)
    return parse_japanese_attitude(clean)


def describe_attitude(text):
    """The short reading shown under the input box, or the error message."""
    try:
        strike, dip = parse_attitude_text(text)
    except ValueError as exc:
        return False, str(exc)
    return True, f"走向 {strike:g}°、傾斜 {dip:g}°（測定値のまま保存。偏角は計算時に補正）"


def check_elevation(z):
    """``z`` as a finite float; ValueError when it is missing (DEM NoData or outside)."""
    if z is None or (isinstance(z, str) and not z.strip()):
        raise ValueError(
            "標高がありません。DEM の範囲外か空白（NoData）です。"
            "空白埋めを実行するか、標高を入力してください。"
        )
    try:
        value = float(z)
    except (TypeError, ValueError):
        raise ValueError(f"標高が数値ではありません: {z!r}") from None
    if not math.isfinite(value):
        raise ValueError("標高が有限の数値ではありません。")
    return value


def build_entry(kind, label, attitude_text, z):
    """A checked outcrop: ``{kind, label, strike, dip, z}`` (strike and dip may be None).

    A boundary may have no attitude; an attitude row must have one.
    """
    label = unicodedata.normalize("NFKC", str(label or "")).strip()
    kind = infer_kind(kind, label)
    if kind not in (KIND_BOUNDARY, KIND_ATTITUDE):
        raise ValueError("種別（境界／姿勢）か区分を入力してください。")
    if kind == KIND_BOUNDARY and not label:
        raise ValueError("境界の区分を入力してください（例: A/B）。")
    z = check_elevation(z)
    if str(attitude_text or "").strip():
        strike, dip = parse_attitude_text(attitude_text)
    elif kind == KIND_ATTITUDE:
        raise ValueError("種別が「姿勢」のときは、走向・傾斜を入力してください。")
    else:
        strike = dip = None
    return {"kind": kind, "label": label, "strike": strike, "dip": dip, "z": z}


COL_KIND, COL_LABEL = 6, 7  # the table's kind and label columns (ui/outcrop_table.py)


def entry_cells(entry, first, second):
    """Table cell texts ``{column: text}`` of ``entry`` at coordinates ``first, second``."""
    strike, dip = entry["strike"], entry["dip"]
    return {
        0: first,
        1: second,
        2: f"{entry['z']:.2f}",
        3: "" if strike is None else f"{strike:g}",
        4: "" if dip is None else f"{dip:g}",
        COL_KIND: KIND_TEXT[entry["kind"]],
        COL_LABEL: entry["label"],
    }


def unique_labels(labels, last=""):
    """Labels for the combo: the last one first, then the others in order, no repeats."""
    seen = []
    for label in [last, *labels]:
        label = str(label or "").strip()
        if label and label not in seen:
            seen.append(label)
    return seen


class EntryMemory:
    """What the next click starts from: the last kind and label."""

    def __init__(self):
        self.kind = KIND_ATTITUDE
        self.label = ""
        self.mode = MODE_JP  # the attitude input mode of the last entry

    def remember(self, entry):
        self.kind, self.label = entry["kind"], entry["label"]


def can_be_reference(record):
    """True for a row a plane can be drawn from: it has a strike and a dip (any kind)."""
    return record.get("strike") is not None and record.get("dip") is not None


# ---------------------------------------------------------------------------
# Attitude input modes (as in GeoTrail: Japanese N-E/W, right-hand rule, dip direction)
# ---------------------------------------------------------------------------
MODE_JP, MODE_RHR, MODE_DIPDIR, MODE_TEXT = "jp", "rhr", "dipdir", "text"


def _number(text, name):
    try:
        value = float(unicodedata.normalize("NFKC", str(text)).strip())
    except ValueError:
        raise ValueError(f"{name}は数値で入力してください。") from None
    if not math.isfinite(value):
        raise ValueError(f"{name}は有限の数値で入力してください。")
    return value


def compose_attitude(mode, values):
    """Text that ``parse_attitude_text`` reads, from the fields of one input mode.

    ``values`` keys by mode: ``jp`` angle, side, dip, direction; ``rhr`` strike, dip;
    ``dipdir`` azimuth, dip; ``text`` text. Everything blank gives ``""`` (a boundary may
    have no attitude); a half-filled mode raises ``ValueError``.
    """
    if mode == MODE_TEXT:
        return str(values.get("text", "")).strip()
    first_key = {MODE_JP: "angle", MODE_RHR: "strike", MODE_DIPDIR: "azimuth"}[mode]
    first, dip = str(values.get(first_key, "")).strip(), str(values.get("dip", "")).strip()
    if not first and not dip:
        return ""
    if not (first and dip):
        raise ValueError("向きと傾斜の両方を入力してください。")
    dip_value = _number(dip, "傾斜")
    if mode == MODE_RHR:
        return f"{_number(first, '走向'):g} {dip_value:g}"
    if mode == MODE_DIPDIR:
        azimuth = _number(first, "傾斜方位")
        if not 0.0 <= azimuth <= 360.0:
            raise ValueError(f"傾斜方位は 0〜360° で入力してください（入力: {azimuth:g}°）。")
        return f"{(azimuth - 90.0) % 360.0:g} {dip_value:g}"
    angle, side = _number(first, "走向"), values.get("side", "E")
    direction = values.get("direction", "")
    if dip_value > 0 and not direction:
        raise ValueError("傾斜方向を選んでください。")
    return f"N{angle:g}{side} {dip_value:g}{direction if dip_value > 0 else ''}"
