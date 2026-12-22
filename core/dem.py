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
MAX_MOSAIC_PIXELS = 100_000_000  # Float32: about 400 MB before compression
WARN_MOSAIC_PIXELS = 25_000_000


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


def _read_grid(path):
    """``(geotransform, cols, rows, crs wkt)`` of the DEM at ``path``.

    Raises:
        ValueError: The DEM cannot be opened or has no CRS.
    """
    try:
        dataset = gdal.Open(path)
    except RuntimeError:  # GDAL raises instead when exceptions are on
        dataset = None
    if dataset is None:
        raise ValueError(f"DEM を開けません: {path}")
    grid = (
        dataset.GetGeoTransform(),
        dataset.RasterXSize,
        dataset.RasterYSize,
        dataset.GetProjection(),
    )
    dataset = None
    if not grid[3]:
        raise ValueError(
            f"座標系（CRS）のない DEM はつなげられません: {os.path.basename(path)}。"
            "「投影法の割り当て」でファイルに座標系を書き込んでから選び直してください。"
        )
    return grid


def _bounds_in(grid, target_wkt):
    """``(xmin, ymin, xmax, ymax)`` of the ``_read_grid`` result in ``target_wkt``."""
    gt, cols, rows, wkt = grid
    corners = [(col, row) for col in (0, cols) for row in (0, rows)]  # all four: may be rotated
    xs = [gt[0] + gt[1] * col + gt[2] * row for col, row in corners]
    ys = [gt[3] + gt[4] * col + gt[5] * row for col, row in corners]
    bounds = (min(xs), min(ys), max(xs), max(ys))
    source, target = _srs(wkt), _srs(target_wkt)
    if source.IsSame(target):
        return bounds
    return osr.CoordinateTransformation(source, target).TransformBounds(*bounds, 21)


def _cell_size(geotransform):
    """``(width, height)`` of one cell, also for a rotated grid."""
    gt = geotransform
    return math.hypot(gt[1], gt[4]), math.hypot(gt[2], gt[5])


def _mosaic_bounds(grids, bounds):
    """Output bounds on the first grid's cells: all ``grids``, limited to ``bounds``."""
    gt, wkt = grids[0][0], grids[0][3]
    cell_x, cell_y = _cell_size(gt)
    boxes = [_bounds_in(grid, wkt) for grid in grids]
    origin_x, origin_y = boxes[0][:2]  # lower-left corner of the main DEM
    xmin = min(box[0] for box in boxes)
    ymin = min(box[1] for box in boxes)
    xmax = max(box[2] for box in boxes)
    ymax = max(box[3] for box in boxes)
    if bounds is not None:
        xmin = max(xmin, bounds[0] - 2 * cell_x)
        ymin = max(ymin, bounds[1] - 2 * cell_y)
        xmax = min(xmax, bounds[2] + 2 * cell_x)
        ymax = min(ymax, bounds[3] + 2 * cell_y)
        if xmin >= xmax or ymin >= ymax:
            raise ValueError("指定した範囲に、選んだ DEM がありません。")
    return (
        _snap(xmin, origin_x, cell_x, -1),
        _snap(ymin, origin_y, cell_y, -1),
        _snap(xmax, origin_x, cell_x, 1),
        _snap(ymax, origin_y, cell_y, 1),
    )


def _check_size(output_bounds, cell_x, cell_y):
    """Refuse a joined DEM too large to make (DEMs far apart)."""
    width = round((output_bounds[2] - output_bounds[0]) / cell_x)
    height = round((output_bounds[3] - output_bounds[1]) / cell_y)
    if width * height > MAX_MOSAIC_PIXELS:
        raise ValueError(
            f"つなげた DEM が大きすぎます（{width:,} × {height:,} 画素、上限 {MAX_MOSAIC_PIXELS:,} 画素）。"
            "離れた DEM を選んでいないか確認するか、対象範囲を指定してください。"
        )
    if width * height > WARN_MOSAIC_PIXELS:
        log_info(f"Large joined DEM: {width} x {height} cells; this may take a while")


def _nan_as_nodata(path, vrt_path):
    """``path``, or a VRT of it declaring NaN as NoData when a float DEM declares none."""
    dataset = gdal.Open(path)
    band = dataset.GetRasterBand(1)
    float_type = band.DataType in (gdal.GDT_Float32, gdal.GDT_Float64)
    undeclared = float_type and band.GetNoDataValue() is None
    band = None
    if undeclared:
        gdal.Translate(vrt_path, dataset, format="VRT", noData=float("nan"))
    dataset = None
    return vrt_path if undeclared else path


def _warp_mosaic(paths, output_path, **options):
    """``gdal.Warp`` the ``paths`` (the last wins); leave no partial file on failure."""
    prefix = f"/vsimem/geol_mosaic_{uuid.uuid4().hex}"
    vrts = [f"{prefix}_{number}.vrt" for number in range(len(paths))]
    done = False
    try:
        sources = [_nan_as_nodata(path, vrt) for path, vrt in zip(paths, vrts)]
        result = gdal.Warp(output_path, sources, **options)
        done = result is not None
        result = None  # close and flush
    finally:
        for vrt in vrts:
            if gdal.VSIStatL(vrt) is not None:
                gdal.Unlink(vrt)
        if not done and os.path.exists(output_path):
            os.remove(output_path)
    if not done:
        raise RuntimeError(f"DEM をつなげられませんでした: {output_path}")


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
        ValueError: A DEM cannot be opened or has no CRS, ``bounds`` touches none
            of the DEMs, or the result would exceed ``MAX_MOSAIC_PIXELS``.
        RuntimeError: The joined DEM cannot be written.
    """
    others = []
    for path in extra_paths:
        if path and path != main_path and path not in others:
            others.append(path)
    if not others:
        return main_path

    grids = [_read_grid(path) for path in [main_path, *others]]
    gt, wkt = grids[0][0], grids[0][3]
    cell_x, cell_y = _cell_size(gt)
    output_bounds = _mosaic_bounds(grids, bounds)
    _check_size(output_bounds, cell_x, cell_y)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    log_info(f"Joining {len(grids)} DEMs into {output_path}")
    _warp_mosaic(
        [*others, main_path],
        output_path,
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
