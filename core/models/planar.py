# -*- coding: utf-8 -*-
"""Single bedding plane through a reference outcrop."""

from ..structure_modeler import create_planar_stratum_raster, strike_dip_to_normal
from .base import StructureModel


class PlanarModel(StructureModel):
    id = "planar"
    label = "平面"
    min_points = 1

    def validate(self, params):
        if params.get("line_xy"):
            raise ValueError("走向線モードは削除されました。基準露頭の平面を使ってください。")
        strike_dip_to_normal(params["strike_deg"], params["dip_deg"])  # raises on bad angles

    def build(self, dem_path, output_path, params, report=None):
        return create_planar_stratum_raster(
            dem_path,
            output_path,
            x0=params["x0"],
            y0=params["y0"],
            z0=params["z0"],
            strike_deg=params["strike_deg"],
            dip_deg=params["dip_deg"],
        )

    def summary(self, params):
        return f"平面 {params['strike_deg']:.0f}/{params['dip_deg']:.0f} 1点"

    def anchor_xy(self, params):
        return params["x0"], params["y0"]
