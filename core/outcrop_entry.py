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
    return True, f"走向 {strike:g}°、傾斜 {dip:g}°（測定値として保存。計算時に偏角を補正）"


def check_elevation(z):
    """``z`` as a finite float; ValueError when it is missing (DEM NoData or outside)."""
    if z is None or (isinstance(z, str) and not z.strip()):
        raise ValueError(
            "標高がありません。DEM の範囲外か空白（NoData）です。"
            "空白埋めを実行するか、標高を入力してください。"
        )
    value = float(z)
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


def entry_cells(entry, first, second):
    """Table cell texts ``{column: text}`` of ``entry`` at coordinates ``first, second``."""
    strike, dip = entry["strike"], entry["dip"]
    return {
        0: first,
        1: second,
        2: f"{entry['z']:.2f}",
        3: "" if strike is None else f"{strike:g}",
        4: "" if dip is None else f"{dip:g}",
        6: KIND_TEXT[entry["kind"]],
        7: entry["label"],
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

    def remember(self, entry):
        self.kind, self.label = entry["kind"], entry["label"]


def can_be_reference(record):
    """True for a row a plane can be drawn from: it has a strike and a dip (any kind)."""
    return record.get("strike") is not None and record.get("dip") is not None
