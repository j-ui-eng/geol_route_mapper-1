# -*- coding: utf-8 -*-
"""Save what the user saw and entered, so a problem can be examined later."""

import datetime
import json
import os
import re

from osgeo import gdal
from qgis.core import Qgis, QgsProject

from .utils import RECENT_MESSAGES


_SECRETS = (
    re.compile(r"(?i)\b((?:password|passwd|api_?key|access_token|token|secret)=)('[^']*'|[^\s&'\"]+)"),
    re.compile(r"(://[^:/@\s]+:)([^@/\s]+)(?=@)"),
)


def mask_source(source):
    """A layer source without passwords: review records are meant to be shared."""
    if source is None:
        return None
    for pattern in _SECRETS:
        source = pattern.sub(r"\1***", source)
    return source


def build_label(plugin_root):
    """Commit and install time written by reinstall.ps1, or a development marker."""
    path = os.path.join(plugin_root, "build.txt")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return "開発版（build.txt なし）"


def dem_info(layer):
    """Describe the selected DEM, including its approximate value range."""
    if layer is None:
        return None
    info = {
        "name": layer.name(),
        "source": mask_source(layer.source()),
        "crs": layer.crs().authid(),
        "size_px": [layer.width(), layer.height()],
        "pixel": [layer.rasterUnitsPerPixelX(), layer.rasterUnitsPerPixelY()],
    }
    try:
        dataset = gdal.Open(layer.source())
        info["min_max_approx"] = list(dataset.GetRasterBand(1).ComputeRasterMinMax(True))
    except Exception as exc:  # the record must still be written
        info["min_max_approx"] = f"取得できません: {exc}"
    return info


def project_layers():
    root = QgsProject.instance().layerTreeRoot()
    return [
        {
            "name": node.name(),
            "group": node.parent().name(),
            "visible": node.isVisible(),
            "valid": node.layer() is not None and node.layer().isValid(),
            "source": mask_source(node.layer().source()) if node.layer() is not None else None,
        }
        for node in root.findLayers()
    ]


def save_review(folder, comment, state, images):
    """Write ``<folder>/<time>/`` with review.md, info.json and PNG images.

    Args:
        state (dict): JSON-serialisable panel inputs.
        images (dict): File stem -> QPixmap (empty pixmaps are skipped).

    Returns:
        str: The created folder.
    """
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    target, number = os.path.join(folder, stamp), 1
    while os.path.exists(target):
        number += 1
        target = os.path.join(folder, f"{stamp}_{number}")
    os.makedirs(target)

    saved = []
    for stem, pixmap in images.items():
        if pixmap is not None and not pixmap.isNull():
            if pixmap.save(os.path.join(target, f"{stem}.png")):
                saved.append(f"{stem}.png")

    info = dict(
        state,
        qgis=Qgis.QGIS_VERSION,
        project=QgsProject.instance().fileName(),
        project_crs=QgsProject.instance().crs().authid(),
        layers=project_layers(),
        messages=list(RECENT_MESSAGES),
    )
    with open(os.path.join(target, "info.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(info, f, ensure_ascii=False, indent=2, default=str)

    lines = [
        f"# レビュー記録 {stamp}",
        "",
        comment.strip() or "（コメントなし）",
        "",
        f"- 版: {state.get('build', '')}",
        f"- 画像: {', '.join(saved) or 'なし'}",
        "- 詳細: info.json",
        "",
    ]
    with open(os.path.join(target, "review.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    return target
