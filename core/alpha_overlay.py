# -*- coding: utf-8 -*-
"""Boundaries of the two-point surface for several alpha values, one colour each."""

import os

from qgis.core import QgsLineSymbol, QgsSingleSymbolRenderer

from .structure_modeler import (
    create_two_point_stratum_raster,
    extract_stratum_contours_and_boundary,
)

OVERLAY_ALPHAS = (0.1, 0.333, 0.6)
COLOURS = ("#1565C0", "#2E7D32", "#EF6C00")


def alpha_boundaries(dem_path, attitudes, alphas, work_dir, group_name, extent=None):
    """One boundary layer per alpha, named ``Boundary_alpha<value>_<group>``."""
    layers = []
    for index, alpha in enumerate(alphas):
        name = f"{group_name}_alpha{index}"
        stratum = os.path.join(work_dir, f"{name}_stratum.tif")
        create_two_point_stratum_raster(dem_path, stratum, attitudes, alpha=alpha)
        layer = extract_stratum_contours_and_boundary(
            dem_path, stratum, output_dir=work_dir, model_name=name, extent=extent
        )["boundary_layer"]
        layer.setName(f"Boundary_alpha{alpha:.2f}_{group_name}")
        symbol = QgsLineSymbol.createSimple(
            {"color": COLOURS[index % len(COLOURS)], "width": "0.5"}
        )
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        layers.append(layer)
    return layers
