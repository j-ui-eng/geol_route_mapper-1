# -*- coding: utf-8 -*-
"""Keep hypothesis vector layers in GeoPackage files next to the project."""

import os

from qgis.core import QgsProject, QgsVectorFileWriter, QgsVectorLayer
from qgis.PyQt.QtXml import QDomDocument


def outputs_dir(fallback_root, project=None):
    """``<project>_geol/`` beside a saved project, else a folder in ``fallback_root``."""
    path = (project or QgsProject.instance()).fileName()
    if path and os.path.isdir(os.path.dirname(path)):
        stem = os.path.splitext(os.path.basename(path))[0]
        return os.path.join(os.path.dirname(path), f"{stem}_geol")
    return os.path.join(fallback_root, "outputs")


def _unused_path(folder, stem):
    """Never overwrite an earlier result."""
    path, number = os.path.join(folder, f"{stem}.gpkg"), 1
    while os.path.exists(path):
        number += 1
        path = os.path.join(folder, f"{stem}_{number}.gpkg")
    return path


def persist_layers(layers, folder, stem):
    """Copy valid vector layers into one GeoPackage and return file-backed layers.

    Names and styles are preserved.

    Raises:
        RuntimeError: If a layer cannot be written or reopened.
    """
    os.makedirs(folder, exist_ok=True)
    safe = "".join("_" if c in '\\/:*?"<>|' else c for c in stem)
    path = _unused_path(folder, safe)
    saved = []
    for source in layers:
        if source is None or not source.isValid():
            continue
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = source.name()
        if os.path.exists(path):
            options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
        result = QgsVectorFileWriter.writeAsVectorFormatV3(
            source, path, QgsProject.instance().transformContext(), options
        )
        if result[0] != QgsVectorFileWriter.NoError:
            raise RuntimeError(f"結果を保存できませんでした ({path}): {result[1]}")
        copy = QgsVectorLayer(f"{path}|layername={source.name()}", source.name(), "ogr")
        if not copy.isValid():
            raise RuntimeError(f"保存した結果を読み込めません: {path}")
        style = QDomDocument()
        source.exportNamedStyle(style)
        copy.importNamedStyle(style)
        saved.append(copy)
    return saved
