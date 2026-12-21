# -*- coding: utf-8 -*-
"""Curved stratum from several outcrops with strike and dip."""

from ..structure_modeler import create_dip_constrained_stratum_raster
from .base import StructureModel


class DipConstrainedModel(StructureModel):
    id = "curved"
    label = "傾斜制約"
    min_points = 1

    def validate(self, params):
        method = params.get("interpolation", "dip_constrained")
        if method != "dip_constrained":
            raise ValueError(
                f"補間手法「{method}」は削除されました。傾斜制約（dip_constrained）だけを使えます。"
            )
        if not params.get("outcrop_attitudes"):
            raise ValueError("走向・傾斜のある露頭が 1 点以上必要です。")

    def build(self, dem_path, output_path, params, report=None):
        return create_dip_constrained_stratum_raster(
            dem_path, output_path, outcrop_attitudes=params["outcrop_attitudes"]
        )

    def summary(self, params):
        return f"傾斜制約 {len(params.get('control_points') or [])}点"

    def anchor_xy(self, params):
        points = params.get("control_points") or params.get("outcrop_attitudes") or []
        if not points:
            raise ValueError("露頭がありません。")
        return points[0][0], points[0][1]
