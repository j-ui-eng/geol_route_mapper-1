# -*- coding: utf-8 -*-
"""Layer tree layout of hypotheses: ``Model_<name>`` / ``Trial_NN_<name>``.

Top-level ``Trial_*`` / ``試行_*`` groups from older projects are still listed,
but are never removed automatically.
"""

import re

from qgis.core import QgsLayerTreeGroup, QgsProject

MODEL_PREFIX = "Model_"
MODEL_PRESETS = ("Monoclinic", "Anticline", "Syncline", "Fold", "Unconformity")
PINNED_KEY = "geolroutemapper/pinned"
SUMMARY_KEY = "geolroutemapper/summary"
_TRIAL = re.compile(r"^(?:Trial|試行)_(\d+)_(.*)$")


def _child_groups(node):
    return [child for child in node.children() if isinstance(child, QgsLayerTreeGroup)]


def _number(group):
    return int(_TRIAL.match(group.name()).group(1))


def is_trial(node):
    return isinstance(node, QgsLayerTreeGroup) and _TRIAL.match(node.name()) is not None


def list_trials(root):
    """Return ``{model name: [trial groups, oldest first]}``."""
    models = {}
    for child in _child_groups(root):
        if child.name().startswith(MODEL_PREFIX):
            trials = [g for g in _child_groups(child) if is_trial(g)]
            if trials:
                models.setdefault(child.name()[len(MODEL_PREFIX):], []).extend(trials)
        elif is_trial(child):
            models.setdefault(_TRIAL.match(child.name()).group(2), []).append(child)
    for trials in models.values():
        trials.sort(key=_number)
    return models


def all_group_names(root):
    """Names of every top-level group and every trial group (for numbering)."""
    names = [g.name() for g in _child_groups(root)]
    return names + [g.name() for trials in list_trials(root).values() for g in trials]


def model_group(root, model_name):
    """Return the parent group of a model, creating it if needed."""
    name = MODEL_PREFIX + model_name
    for child in _child_groups(root):
        if child.name() == name:
            return child
    # Keep models above the basemap, in the order they were created.
    names = [child.name() for child in root.children()]
    if "Basemap" in names:
        return root.insertGroup(names.index("Basemap"), name)
    return root.addGroup(name)


def remove_trial(group, project=None):
    """Remove a trial group and its layers, and its model group if now empty."""
    proj = project or QgsProject.instance()
    parent = group.parent()
    layer_ids = [node.layerId() for node in group.findLayers()]
    parent.removeChildNode(group)
    proj.removeMapLayers(layer_ids)
    if parent.name().startswith(MODEL_PREFIX) and not parent.children():
        parent.parent().removeChildNode(parent)


def prune(model_name, keep, project=None):
    """Keep the newest ``keep`` unpinned trials of a model (0 = no limit).

    Returns:
        list[str]: Names of the removed trial groups.
    """
    proj = project or QgsProject.instance()
    if keep <= 0:
        return []
    parent_name = MODEL_PREFIX + model_name
    candidates = [
        group
        for group in list_trials(proj.layerTreeRoot()).get(model_name, [])
        if group.parent().name() == parent_name
        and not group.customProperty(PINNED_KEY, False) in (True, "true", 1)
    ]
    removed = []
    for group in candidates[: max(0, len(candidates) - keep)]:
        removed.append(group.name())
        remove_trial(group, proj)
    return removed


def is_pinned(group):
    return group.customProperty(PINNED_KEY, False) in (True, "true", 1)
