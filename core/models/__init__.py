# -*- coding: utf-8 -*-
"""Registry of structure models, keyed by the ``mode`` of a trial."""

from .boundary import BoundaryAttitudeModel
from .dip_constrained import DipConstrainedModel
from .planar import PlanarModel

MODELS = {
    model.id: model for model in (PlanarModel(), DipConstrainedModel(), BoundaryAttitudeModel())
}


def get_model(mode):
    try:
        return MODELS[mode]
    except KeyError:
        raise ValueError(f"このモデル「{mode}」には対応していません。") from None
