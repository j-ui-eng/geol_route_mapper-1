# -*- coding: utf-8 -*-
"""Boundary surface that follows the averaged bedding around it.

``params``:
    outcrops: rows ``[x, y, z, strike|None, dip|None, kind, label]``; one array holds
        every table row, so a boundary point that also has an attitude is stored once.
    target_boundary: label of the boundary to draw, e.g. ``"A/B"``.
    attitude_labels: labels whose readings the surface follows; None picks the units
        on both sides of the target.
    smoothness: ``local`` / ``standard`` (default) / ``smooth`` / ``almost_planar``.
    integration: ``line`` (default; straight-line integral from each boundary point) or
        ``poisson`` (global least squares on a grid; gives a smoother surface for a nearly
        planar bed with noisy readings, but had a larger error than ``line`` on gentle folds
        in the synthetic tests).
    boundary_weight: prior weight of a target-boundary row that carries an attitude
        (default 2.0; ordinary attitudes weigh 1).
    suppress_outliers: lower the weight of readings far from their surroundings
        (default True); they are reported either way.
"""

import json
import math
from collections import OrderedDict
from types import SimpleNamespace

import numpy as np

from ..attitude_field import (
    DEFAULT_INTEGRATION,
    DEFAULT_SMOOTHNESS,
    SMOOTHNESS,
    AttitudeField,
    PoissonSurface,
    check_integration,
    check_smoothness,
    outlier_report,
    outlier_warnings,
    robust_fit,
    coarse_axes,
    side_check,
    stratum_elevation,
    upsample,
)
from ..boundary_rows import (
    DIP,
    KIND,
    KIND_ATTITUDE,
    KIND_BOUNDARY,
    LABEL,
    STRIKE,
    TABLE_ROW,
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


DEFAULT_BOUNDARY_WEIGHT = 2.0


def boundary_weight(params):
    """Prior weight of a target-boundary reading (positive, finite; default 2.0)."""
    value = params.get("boundary_weight")
    if value is None:
        return DEFAULT_BOUNDARY_WEIGHT
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"boundary_weight は 0 より大きい有限の数です（入力値: {value}）。")
    return value


ANALYSIS_CACHE_SIZE = 8
_ANALYSES = OrderedDict()


def clear_cache():
    """Forget the solved runs (tests; a run is rebuilt from ``params`` on demand)."""
    _ANALYSES.clear()


def _is_target_boundary(row, target):
    return row[KIND] == KIND_BOUNDARY and row[LABEL] == target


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
        for row in rows:
            number = row[TABLE_ROW]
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
        check_integration(params.get("integration") or DEFAULT_INTEGRATION)
        boundary_weight(params)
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

    def _analysis(self, params):
        """The run of ``params``, shared by ``build``, ``surface_at`` and ``diagnose``.

        Keyed by everything in ``params`` (rows with their corrected strikes, labels,
        smoothness, outlier switch, weight, integration), so equal input gives the same
        field and the same solved surface; the last few runs are kept.
        """
        key = json.dumps(params, sort_keys=True, default=repr)
        run = _ANALYSES.get(key)
        if run is None:
            run = self._compute(params)
            _ANALYSES[key] = run
            while len(_ANALYSES) > ANALYSIS_CACHE_SIZE:
                _ANALYSES.popitem(last=False)
        else:
            _ANALYSES.move_to_end(key)
        return run

    @staticmethod
    def _elevation(run, x, y):
        """Elevation of the run's surface at the points, by its integration."""
        if run.integration == "poisson":
            if run.surface is None:
                run.surface = PoissonSurface(run.anchors, run.field)
            return run.surface(x, y)
        return stratum_elevation(run.anchors, run.field, x, y)

    def _compute(self, params):
        """Everything a run needs: rows, choice, robust fit, field and anchors."""
        rows, target, labels = _rows_and_choice(params)
        smoothness = params.get("smoothness") or DEFAULT_SMOOTHNESS
        references = [
            (row[TABLE_ROW], row)
            for row in rows
            if has_attitude(row) and row[LABEL] in labels
        ]
        readings = [(row[X], row[Y], row[STRIKE], row[DIP]) for _, row in references]
        base = [boundary_weight(params) if _is_target_boundary(row, target) else 1.0 for _, row in references]
        fit = robust_fit(readings, smoothness, bool(params.get("suppress_outliers", True)), base)
        return SimpleNamespace(
            rows=rows,
            target=target,
            labels=labels,
            fit=fit,
            references=[(no, row[LABEL], row[X], row[Y], row[KIND]) for no, row in references],
            field=AttitudeField(readings, smoothness, fit.weights),
            anchors=[r[:3] for r in target_rows(rows, target)],
            integration=params.get("integration") or DEFAULT_INTEGRATION,
            surface=None,
        )

    def build(self, dem_path, output_path, params, report=None):
        run = self._analysis(params)
        field, anchors = run.field, run.anchors
        terrain, nodata, gt, proj, _, _ = _read_dem_grid(dem_path)
        rows, cols = terrain.shape
        u = coarse_axes(cols, MAX_COARSE)
        v = coarse_axes(rows, MAX_COARSE)
        uu, vv = np.meshgrid(u, v)
        x = gt[0] + uu * gt[1] + vv * gt[2]
        y = gt[3] + uu * gt[4] + vv * gt[5]
        if run.integration == "poisson" and run.surface is None:
            run.surface = PoissonSurface(run.anchors, field)
        # this run's own slope cut-backs (those met while solving, plus the new ones), not an earlier call's
        field.clamped = 0 if run.surface is None else run.surface.solve_clamped
        coarse = self._elevation(run, x.ravel(), y.ravel()).reshape(x.shape)
        _mask_and_write_stratum(output_path, terrain, nodata, gt, proj, upsample(coarse, rows, cols))
        if report is not None:
            report.setdefault("warnings", []).extend(field.warnings())
        log_info(f"Created boundary stratum raster ({len(anchors)} boundary points) at {output_path}")
        return output_path

    def surface_at(self, params, points):
        run = self._analysis(params)
        return self._elevation(run, [p[0] for p in points], [p[1] for p in points])

    def diagnose(self, params):
        run = self._analysis(params)
        check = side_check(
            run.rows, run.target, run.labels,
            lambda xs, ys: self._elevation(run, xs, ys),
        )
        outliers = outlier_report(run.fit, run.references)
        warnings = outlier_warnings(outliers)  # the clamp note comes from build()
        if not check["judged"]:
            warnings.append(f"境界の両側の判定: {check['reason']}")
        elif check["reversed"]:
            names = "、".join(f"{r['no']} 行目（{r['label']}）" for r in check["reversed"])
            warnings.append(
                f"{len(check['reversed'])} 点の姿勢が境界の反対側にあります: {names}。"
                "区分の付け間違いか、別の構造の姿勢の可能性があります。"
            )
        return {"warnings": warnings, "side_check": check, "outlier_checks": outliers}

    def summary(self, params):
        rows, target, labels = _rows_and_choice(params)
        smooth = SMOOTHNESS[params.get("smoothness") or DEFAULT_SMOOTHNESS][0]
        return (
            f"境界 {target} 基準 {len(target_rows(rows, target))}点＋姿勢 "
            f"{len(reference_rows(rows, labels))}点・{smooth}"
            + ("・Poisson" if (params.get("integration") or DEFAULT_INTEGRATION) == "poisson" else "")
        )

    def anchor_xy(self, params):
        rows, target, _ = _rows_and_choice(params)
        anchors = target_rows(rows, target) or rows
        if not anchors:
            raise ValueError("露頭がありません。")
        return anchors[0][X], anchors[0][Y]
