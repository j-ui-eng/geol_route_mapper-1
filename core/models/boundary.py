# -*- coding: utf-8 -*-
"""Boundary surface that follows the averaged bedding around it.

``params``:
    outcrops: rows ``[x, y, z, strike|None, dip|None, kind, label]``; one array holds
        every table row, so a boundary point that also has an attitude is stored once.
    target_boundary: label of the boundary to draw, e.g. ``"A/B"``.
    attitude_labels: labels whose readings the surface follows; None picks the units
        on both sides of the target.
    smoothness: ``local`` / ``standard`` (default) / ``smooth`` / ``almost_planar``.
"""

import numpy as np

from ..attitude_field import (
    DEFAULT_SMOOTHNESS,
    SMOOTHNESS,
    AttitudeField,
    check_smoothness,
    coarse_axes,
    side_check,
    stratum_elevation,
    upsample,
)
from ..boundary_rows import (
    DIP,
    KIND,
    KIND_ATTITUDE,
    STRIKE,
    X,
    Y,
    boundary_labels,
    default_attitude_labels,
    has_attitude,
    normalise_rows,
    reference_rows,
    target_rows,
)
from ..errors import ModelInputError
from ..interpolation import check_no_duplicates
from ..structure_modeler import (
    _mask_and_write_stratum,
    _read_dem_grid,
    strike_dip_to_normal,
)
from ..utils import log_info
from .base import StructureModel

MAX_COARSE = 256


def _rows_and_choice(params):
    """Normalised rows, the target boundary and the reference labels of ``params``."""
    rows = normalise_rows(params.get("outcrops") or [])
    target = (params.get("target_boundary") or "").strip()
    labels = params.get("attitude_labels")
    if labels is None:
        labels = default_attitude_labels(rows, target)
    return rows, target, list(labels)


class BoundaryAttitudeModel(StructureModel):
    id = "boundary"
    label = "境界＋周囲姿勢"
    min_points = 1

    def validate(self, params):
        rows, target, labels = _rows_and_choice(params)
        if not rows:
            raise ModelInputError("露頭がありません。", "露頭の表に境界と姿勢を入力してください。")
        for number, row in enumerate(rows, start=1):
            if not row[KIND]:
                raise ModelInputError(
                    f"露頭 {number} 行目の種別と区分が空です。", "種別（境界／姿勢）か区分（A/B や A）を入力してください。"
                )
            if (row[STRIKE] is None) != (row[DIP] is None):
                raise ModelInputError(
                    f"露頭 {number} 行目の走向と傾斜が片方だけです。", "両方を入力するか、両方を空にしてください。"
                )
            if row[KIND] == KIND_ATTITUDE and not has_attitude(row):
                raise ModelInputError(
                    f"露頭 {number} 行目（種別: 姿勢）に走向・傾斜がありません。",
                    "走向と傾斜を入力するか、この行を使用から外してください。",
                )
            if has_attitude(row):
                strike_dip_to_normal(row[STRIKE], row[DIP])  # raises on bad angles
        check_smoothness(params.get("smoothness") or DEFAULT_SMOOTHNESS)
        if not target:
            raise ModelInputError("対象境界が選ばれていません。", "境界の行（例: A/B）を入力し、対象境界を選んでください。")
        anchors = target_rows(rows, target)
        if not anchors:
            raise ModelInputError(
                f"対象境界「{target}」の境界露頭がありません。",
                f"種別「境界」・区分「{target}」の行を追加するか、対象境界を選び直してください（候補: {'、'.join(boundary_labels(rows)) or 'なし'}）。",
            )
        check_no_duplicates([[a[X], a[Y]] for a in anchors])
        if not reference_rows(rows, labels):
            raise ModelInputError(
                "参考にする姿勢が 0 件です。",
                "走向・傾斜のある露頭を入力し、「参考にする姿勢」の区分にチェックを入れてください。",
            )

    def _field_and_anchors(self, params):
        rows, target, labels = _rows_and_choice(params)
        field = AttitudeField(
            ((r[X], r[Y], r[STRIKE], r[DIP]) for r in reference_rows(rows, labels)),
            params.get("smoothness") or DEFAULT_SMOOTHNESS,
        )
        return rows, target, labels, field, [r[:3] for r in target_rows(rows, target)]

    def build(self, dem_path, output_path, params, report=None):
        _, _, _, field, anchors = self._field_and_anchors(params)
        terrain, nodata, gt, proj, _, _ = _read_dem_grid(dem_path)
        rows, cols = terrain.shape
        u = coarse_axes(cols, MAX_COARSE)
        v = coarse_axes(rows, MAX_COARSE)
        uu, vv = np.meshgrid(u, v)
        x = gt[0] + uu * gt[1] + vv * gt[2]
        y = gt[3] + uu * gt[4] + vv * gt[5]
        coarse = stratum_elevation(anchors, field, x.ravel(), y.ravel()).reshape(x.shape)
        _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, upsample(coarse, rows, cols))
        if report is not None:
            report.setdefault("warnings", []).extend(field.warnings())
        log_info(f"Created boundary stratum raster ({len(anchors)} boundary points) at {output_path}")
        return output_path

    def surface_at(self, params, points):
        _, _, _, field, anchors = self._field_and_anchors(params)
        return stratum_elevation(anchors, field, [p[0] for p in points], [p[1] for p in points])

    def diagnose(self, params):
        rows, target, labels, field, anchors = self._field_and_anchors(params)
        check = side_check(
            rows, target, labels, lambda xs, ys: stratum_elevation(anchors, field, xs, ys)
        )
        warnings = list(field.warnings())
        if not check["judged"]:
            warnings.append(f"境界の両側の判定: {check['reason']}")
        elif check["reversed"]:
            names = "、".join(f"{r['no']} 行目（{r['label']}）" for r in check["reversed"])
            warnings.append(
                f"{len(check['reversed'])} 点の姿勢が境界の反対側にあります: {names}。"
                "区分の付け間違いか、別の構造の姿勢の可能性があります。"
            )
        return {"warnings": warnings, "side_check": check}

    def summary(self, params):
        rows, target, labels = _rows_and_choice(params)
        smooth = SMOOTHNESS[params.get("smoothness") or DEFAULT_SMOOTHNESS][0]
        return (
            f"境界 {target} 基準 {len(target_rows(rows, target))}点＋姿勢 "
            f"{len(reference_rows(rows, labels))}点・{smooth}"
        )

    def anchor_xy(self, params):
        rows, target, _ = _rows_and_choice(params)
        anchors = target_rows(rows, target) or rows
        if not anchors:
            raise ValueError("露頭がありません。")
        return anchors[0][X], anchors[0][Y]
