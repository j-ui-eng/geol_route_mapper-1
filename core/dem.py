# -*- coding: utf-8 -*-
"""DEM preparation steps: NoData fill, joining several DEMs.

Order used by the basemap: fill NoData, then reproject, then clip. Filling after the
reprojection would also fill the empty corners the warp creates outside the source.
"""

import math
import os
import tempfile
import re
import uuid

from osgeo import gdal, osr
from qgis.core import Qgis, QgsRasterLayer

from .utils import LOG_TAG, log_error, log_info, notify_user

FILL_DISTANCE_DEFAULT = 10  # pixels
FILL_DISTANCE_MAX = 100
MOSAIC_NODATA = -9999.0


def nodata_value(dem_layer):
    """The NoData value of band 1, or None when the file defines none."""
    dataset = gdal.Open(dem_layer.source())
    if dataset is None:
        raise ValueError("DEM を開けません。")
    try:
        return dataset.GetRasterBand(1).GetNoDataValue()
    finally:
        dataset = None


def fill_nodata(dem_layer, distance=FILL_DISTANCE_DEFAULT, output_dir=None, iface=None):
    """Return a DEM layer whose NoData holes are interpolated (``gdal.FillNodata``).

    A DEM without a NoData value is returned unchanged (and the user is told).
    Raises ValueError for an unreadable DEM or a bad distance, RuntimeError when the
    fill fails.
    """
    if dem_layer is None or not dem_layer.isValid():
        raise ValueError("有効な DEM を選択してください。")
    distance = int(distance)
    if not 1 <= distance <= FILL_DISTANCE_MAX:
        raise ValueError(f"検索距離は 1〜{FILL_DISTANCE_MAX} 画素で指定してください。")
    if nodata_value(dem_layer) is None:
        notify_user(
            iface,
            LOG_TAG,
            "この DEM には NoData 値が設定されていないため、空白埋めは行いません。",
            level=Qgis.Info,
        )
        return dem_layer

    folder = output_dir or os.path.dirname(dem_layer.source()) or "."
    if output_dir:
        os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", dem_layer.name()).strip("_") or "dem"
    output = os.path.join(folder, f"{stem}_filled_{uuid.uuid4().hex[:6]}.tif")
    source = None
    target = None
    try:
        source = gdal.Open(dem_layer.source())
        driver = gdal.GetDriverByName("GTiff")
        target = driver.CreateCopy(output, source, options=["COMPRESS=LZW"])
        if target is None:
            raise RuntimeError(f"出力を作成できません: {output}")
        band = target.GetRasterBand(1)
        if gdal.FillNodata(band, None, distance, 0) != 0:
            raise RuntimeError("gdal.FillNodata がエラーを返しました。")
        band.FlushCache()
        target.FlushCache()
    except Exception as exc:
        target = source = None
        if os.path.exists(output):
            os.remove(output)
        log_error("DEM NoData fill failed", exc)
        raise RuntimeError(f"DEM の空白（NoData）埋めに失敗しました: {exc}") from exc
    finally:
        target = source = None
    layer = QgsRasterLayer(output, f"{dem_layer.name()}_filled")
    if not layer.isValid():
        raise RuntimeError(f"埋めた DEM を読み込めません: {output}")
    log_info(f"Filled DEM NoData (distance={distance}px): {output}")
    return layer


def add_below(project, layer, source, visible=True):
    """Add ``layer`` to ``project`` right under ``source`` in the layer tree (end of the tree if ``source`` is not there).

    ``visible=False`` adds it switched off (a derived DEM would otherwise cover the map).
    """
    project.addMapLayer(layer, False)
    node = project.layerTreeRoot().findLayer(source.id()) if source is not None else None
    if node is None or node.parent() is None:
        added = project.layerTreeRoot().addLayer(layer)
    else:
        parent = node.parent()
        added = parent.insertLayer(parent.children().index(node) + 1, layer)
    if added is not None:
        added.setItemVisibilityChecked(visible)


def check_dem(dem_layer):
    """Raise ValueError (Japanese, with the next action) when the DEM cannot be used."""
    if dem_layer is None:
        raise ValueError("DEM が選択されていません。有効な DEM を選択してください。")
    if not dem_layer.isValid():
        raise ValueError(
            f"DEM「{dem_layer.name()}」を読み込めません。ファイルが移動・破損していないか確認し、"
            "別の DEM を選択してください。"
        )
    dataset = gdal.Open(dem_layer.source())
    if dataset is None:
        raise ValueError(
            f"DEM「{dem_layer.name()}」のファイルを開けません。ファイルの場所を確認してください。"
        )
    dataset = None


def _snap(value, origin, cell, outward):
    """``value`` moved onto the grid that starts at ``origin`` (outward < 0: down, else up)."""
    steps = (value - origin) / cell
    steps = math.floor(steps + 1e-9) if outward < 0 else math.ceil(steps - 1e-9)
    return origin + steps * cell


def _srs(wkt):
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _bounds_in(path, target_wkt):
    """``(xmin, ymin, xmax, ymax)`` of the raster at ``path`` in ``target_wkt``."""
    dataset = gdal.Open(path)
    if dataset is None:
        raise ValueError(f"DEM を開けません: {path}")
    try:
        gt = dataset.GetGeoTransform()
        xs = (gt[0], gt[0] + gt[1] * dataset.RasterXSize)
        ys = (gt[3], gt[3] + gt[5] * dataset.RasterYSize)
        source = _srs(dataset.GetProjection())
    finally:
        dataset = None
    bounds = (min(xs), min(ys), max(xs), max(ys))
    target = _srs(target_wkt)
    if source.IsSame(target):
        return bounds
    return osr.CoordinateTransformation(source, target).TransformBounds(*bounds, 21)


def mosaic_dems(main_path, extra_paths, output_path, bounds=None):
    """Write the DEM at ``main_path`` and the ``extra_paths`` DEMs as one GeoTIFF.

    Plain GDAL (no Qt, no QGIS objects, no NumPy): paths in, a path out.
    The result keeps the CRS and cell size of the main DEM (which should be in
    ground metres) and lines up with its cells. The other DEMs are reprojected
    bilinearly. Where DEMs overlap, the main DEM wins; among the others, the later
    one in ``extra_paths`` wins. Cells no DEM covers are NoData.

    ``bounds`` ``(xmin, ymin, xmax, ymax)`` in the main DEM's CRS limits the result
    to that range plus two cells: joining whole DEMs for a small range is slow.

    Returns ``main_path`` itself when there is no other DEM, else ``output_path``.

    Raises:
        ValueError: A DEM cannot be opened, or ``bounds`` touches none of the DEMs.
        RuntimeError: The joined DEM cannot be written.
    """
    others = []
    for path in extra_paths:
        if path and path != main_path and path not in others:
            others.append(path)
    if not others:
        return main_path

    dataset = gdal.Open(main_path)
    if dataset is None:
        raise ValueError(f"DEM を開けません: {main_path}")
    try:
        gt = dataset.GetGeoTransform()
        rows = dataset.RasterYSize
        wkt = dataset.GetProjection()
    finally:
        dataset = None
    cell_x, cell_y = abs(gt[1]), abs(gt[5])
    origin_x, origin_y = gt[0], gt[3] + gt[5] * rows  # lower-left corner

    boxes = [_bounds_in(path, wkt) for path in [main_path, *others]]
    xmin = min(box[0] for box in boxes)
    ymin = min(box[1] for box in boxes)
    xmax = max(box[2] for box in boxes)
    ymax = max(box[3] for box in boxes)
    if bounds is not None:
        wanted = (
            bounds[0] - 2 * cell_x,
            bounds[1] - 2 * cell_y,
            bounds[2] + 2 * cell_x,
            bounds[3] + 2 * cell_y,
        )
        xmin, ymin = max(xmin, wanted[0]), max(ymin, wanted[1])
        xmax, ymax = min(xmax, wanted[2]), min(ymax, wanted[3])
        if xmin >= xmax or ymin >= ymax:
            raise ValueError("指定した範囲に、選んだ DEM がありません。")
    output_bounds = (
        _snap(xmin, origin_x, cell_x, -1),
        _snap(ymin, origin_y, cell_y, -1),
        _snap(xmax, origin_x, cell_x, 1),
        _snap(ymax, origin_y, cell_y, 1),
    )
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    log_info(f"Joining {len(others) + 1} DEMs into {output_path}")
    result = gdal.Warp(
        output_path,
        [*others, main_path],  # the last source wins where they overlap
        format="GTiff",
        dstSRS=wkt,
        outputBounds=output_bounds,
        xRes=cell_x,
        yRes=cell_y,
        resampleAlg="bilinear",
        dstNodata=MOSAIC_NODATA,
        outputType=gdal.GDT_Float32,
        creationOptions=["COMPRESS=DEFLATE", "TILED=YES"],
        multithread=True,
    )
    if result is None:
        raise RuntimeError(f"DEM をつなげられませんでした: {output_path}")
    result = None  # close and flush
    return output_path


def with_exact_range(path):
    """A temporary VRT of ``path`` whose stored range is the true one.

    A VRT inherits the source's statistics, so removing them is not enough:
    the exact minimum and maximum are computed and written over them. The source
    file and its side files are not changed.

    Raises:
        RuntimeError: If the raster cannot be read.
    """
    target = os.path.join(tempfile.mkdtemp(prefix="geol_contour_input_"), "input.vrt")
    vrt = gdal.Translate(target, path, format="VRT")
    if vrt is None:
        raise RuntimeError(f"ラスタを読めません: {path}")
    for index in range(1, vrt.RasterCount + 1):
        band = vrt.GetRasterBand(index)
        # (False,) reads every cell instead of trusting overviews or metadata.
        low, high = band.ComputeRasterMinMax(False)
        band.SetMetadataItem("STATISTICS_MINIMUM", repr(float(low)))
        band.SetMetadataItem("STATISTICS_MAXIMUM", repr(float(high)))
        band.SetMetadataItem("STATISTICS_APPROXIMATE", "NO")
    vrt = None  # write the file
    return target
