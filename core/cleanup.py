# -*- coding: utf-8 -*-
"""Set aside generated files that the project no longer uses. Nothing is deleted."""

import os
import time

from qgis.core import QgsProject

EXTENSIONS = (".gpkg", ".tif")
SIDECARS = (".aux.xml", "-wal", "-shm")
UNUSED_DIR = "_unused"
GROUP_KEYS = ("geol_route_mapper/profile_dem", "geol_route_mapper/profile_stratum")


def _used_names(project):
    """File names referenced by any layer or by a trial group's section data.

    Compared by name only, so a moved project folder is still protected.
    """
    paths = [layer.source().split("|")[0] for layer in project.mapLayers().values()]
    groups = [project.layerTreeRoot()]
    while groups:
        node = groups.pop()
        paths += [str(node.customProperty(key, "")) for key in GROUP_KEYS]
        groups += [child for child in node.children() if hasattr(child, "findGroups")]
    return {os.path.normcase(os.path.basename(path)) for path in paths if path}


def find_unused(folder, project=None):
    """``(unused paths, total bytes of all generated files, unused bytes)``.

    Only the files directly in ``folder`` are considered; trial JSON and review
    records live in subfolders and are never touched.
    """
    if not os.path.isdir(folder):
        return [], 0, 0
    used = _used_names(project or QgsProject.instance())
    unused, total, freed = [], 0, 0
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not (os.path.isfile(path) and name.lower().endswith(EXTENSIONS)):
            continue
        size = os.path.getsize(path)
        total += size
        if os.path.normcase(name) not in used:
            unused.append(path)
            freed += size
    return unused, total, freed


def set_aside(paths, folder):
    """Move ``paths`` (and sidecar files) to ``folder/_unused/<time>/``.

    Returns:
        tuple: The destination and the paths that could not be moved.
    """
    target = os.path.join(folder, UNUSED_DIR, time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(target, exist_ok=True)
    failed = []
    for path in paths:
        for source in [path, *(path + suffix for suffix in SIDECARS)]:
            if not os.path.exists(source):
                continue
            try:
                os.rename(source, os.path.join(target, os.path.basename(source)))
            except OSError:
                failed.append(source)  # in use, or a name already moved there
    return target, failed
