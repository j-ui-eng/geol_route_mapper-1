# -*- coding: utf-8 -*-
"""Layer tree layout of hypotheses: flat ``Trial_NN_<model name>`` groups.

Projects from older versions kept trials inside ``Model_<name>`` groups, or used
``試行_NN_<name>``. Those are still listed and can be removed, but nothing creates
them any more and nothing is removed automatically.
"""

import re

from qgis.core import QgsLayerTreeGroup, QgsProject

LEGACY_MODEL_PREFIX = "Model_"
MODEL_PRESETS = ("Monoclinic", "Fold")
SUMMARY_KEY = "geolroutemapper/summary"
_TRIAL = re.compile(r"^(?:Trial|試行)_(\d+)_(.*)$")


def _child_groups(node):
    return [child for child in node.children() if isinstance(child, QgsLayerTreeGroup)]


def _number(group):
    return int(_TRIAL.match(group.name()).group(1))


def is_trial(node):
    return isinstance(node, QgsLayerTreeGroup) and _TRIAL.match(node.name()) is not None


def model_name_of(group):
    """The model name part of a trial group's name."""
    return _TRIAL.match(group.name()).group(2)


def list_trials(root):
    """Trial groups, oldest first (top level, plus those inside legacy ``Model_*``)."""
    trials = []
    for child in _child_groups(root):
        if child.name().startswith(LEGACY_MODEL_PREFIX):
            trials += [g for g in _child_groups(child) if is_trial(g)]
        elif is_trial(child):
            trials.append(child)
    return sorted(trials, key=_number)


def all_group_names(root):
    """Names of every top-level group and every trial group (for numbering)."""
    return [g.name() for g in _child_groups(root)] + [g.name() for g in list_trials(root)]


def add_trial_group(root, name):
    """A new top-level group, placed above the basemap."""
    names = [child.name() for child in root.children()]
    if "Basemap" in names:
        return root.insertGroup(names.index("Basemap"), name)
    return root.addGroup(name)


def remove_trial(group, project=None):
    """Remove a trial group and its layers (and an emptied legacy ``Model_*`` group)."""
    proj = project or QgsProject.instance()
    parent = group.parent()
    layer_ids = [node.layerId() for node in group.findLayers()]
    parent.removeChildNode(group)
    proj.removeMapLayers(layer_ids)
    if parent.name().startswith(LEGACY_MODEL_PREFIX) and not parent.children():
        parent.parent().removeChildNode(parent)
