# -*- coding: utf-8 -*-
"""Outcrop rows of the boundary model, and the rules for kinds and labels.

A row is ``[x, y, z, strike, dip, kind, label]``. ``strike`` and ``dip`` are None where
none was measured (allowed for a boundary point). ``kind`` is ``"boundary"`` (a contact
between two units, label ``"A/B"``) or ``"attitude"`` (a bedding reading inside one
unit, label ``"A"``).
"""

KIND_BOUNDARY = "boundary"
KIND_ATTITUDE = "attitude"
KIND_TEXT = {KIND_BOUNDARY: "境界", KIND_ATTITUDE: "姿勢"}

X, Y, Z, STRIKE, DIP, KIND, LABEL, TABLE_ROW = range(8)

_KIND_NAMES = {
    "boundary": KIND_BOUNDARY,
    "境界": KIND_BOUNDARY,
    "attitude": KIND_ATTITUDE,
    "姿勢": KIND_ATTITUDE,
}


def parse_kind(text):
    """``"boundary"`` / ``"attitude"`` for a typed kind; "" for blank; ValueError otherwise."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        return _KIND_NAMES[text.lower()]
    except KeyError:
        raise ValueError(f"種別「{text}」は使えません。「境界」か「姿勢」を入力してください。") from None


def infer_kind(kind_text, label):
    """The kind of a row: as typed, else from the label.

    A label with ``/`` is a boundary, any other label is an attitude, and a row with
    neither stays "" so that the person is asked.
    """
    kind = parse_kind(kind_text)
    if kind:
        return kind
    label = (label or "").strip()
    if not label:
        return ""
    return KIND_BOUNDARY if "/" in label else KIND_ATTITUDE


def split_label(label):
    """``["A", "B"]`` for ``"A/B"``; None when the label is not two units."""
    parts = [part.strip() for part in str(label).split("/")]
    return parts if len(parts) == 2 and all(parts) else None


def has_attitude(row):
    return row[STRIKE] is not None and row[DIP] is not None


def boundary_labels(rows):
    """Labels of the boundary rows, in order of first appearance."""
    seen = []
    for row in rows:
        if row[KIND] == KIND_BOUNDARY and row[LABEL] not in seen:
            seen.append(row[LABEL])
    return seen


def target_rows(rows, target):
    """The boundary rows of ``target``: the position anchors of the surface."""
    return [row for row in rows if row[KIND] == KIND_BOUNDARY and row[LABEL] == target]


def reference_rows(rows, labels):
    """Rows with an attitude whose label is in ``labels``: what the surface follows."""
    return [row for row in rows if has_attitude(row) and row[LABEL] in labels]


def default_attitude_labels(rows, target):
    """The units on both sides of ``target`` (``A`` and ``B`` for ``A/B``) that have readings.

    The contact's own readings are used too when its rows carry an attitude.
    """
    labels = [
        unit
        for unit in split_label(target) or []
        if any(row[KIND] == KIND_ATTITUDE and row[LABEL] == unit and has_attitude(row) for row in rows)
    ]
    if any(has_attitude(row) for row in target_rows(rows, target)):
        labels.append(target)
    return labels


def normalise_rows(rows):
    """Rows as ``[x, y, z, strike|None, dip|None, kind, label, table_row]`` lists (kind inferred).

    ``table_row`` is the 1-based row of the person's table (rows switched off are skipped
    before this point); without it the position in ``rows`` is used.
    """
    result = []
    for number, row in enumerate(rows, start=1):
        if len(row) < 3:
            raise ValueError(f"{number} 行目に X, Y, Z がありません。")
        row = list(row) + [None] * (8 - len(row))
        label = str(row[LABEL] or "").strip()
        kind = infer_kind(row[KIND] or "", label)
        strike = None if row[STRIKE] in (None, "") else float(row[STRIKE])
        dip = None if row[DIP] in (None, "") else float(row[DIP])
        result.append([float(row[X]), float(row[Y]), float(row[Z]), strike, dip, kind, label, int(row[TABLE_ROW] or number)])
    return result
