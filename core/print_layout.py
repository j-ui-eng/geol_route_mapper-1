# -*- coding: utf-8 -*-
"""Print layout for a black-and-white field map: one layout, one page per tile.

``plan_pages`` is pure arithmetic (testable without QGIS). ``create_print_layout``
builds the ``QgsPrintLayout``. Ground distances are in metres of a projected CRS,
so the scale of every map item is exact.
"""

import math

from . import layer_select

# Paper in mm, portrait (width, height). B4 is JIS B4.
PAPERS = {"A4": (210.0, 297.0), "B4": (257.0, 364.0), "A3": (297.0, 420.0)}
SCALES = (2500, 5000, 10000)
MARGIN_MM = 10.0  # blank border around the map on each page
OVERLAP_MM = 10.0  # shared strip between neighbouring pages (on paper)
CONFIRM_ABOVE = 20  # more pages than this need a confirmation
_EPS = 1e-6


def page_size_mm(paper, landscape):
    """``(width, height)`` in mm of ``paper`` in the chosen orientation."""
    width, height = PAPERS[paper]
    return (height, width) if landscape else (width, height)


def map_size_mm(paper, landscape, margin=MARGIN_MM):
    """Size of the map frame on one page."""
    width, height = page_size_mm(paper, landscape)
    return width - 2 * margin, height - 2 * margin


def _count(total, tile, step):
    if total <= tile + _EPS:
        return 1
    return int(math.ceil((total - tile) / step - _EPS)) + 1


def plan_pages(
    width_m, height_m, scale, paper="A4", landscape=False, margin=MARGIN_MM, overlap=OVERLAP_MM
):
    """How many pages cover a ground area of ``width_m`` x ``height_m``.

    Returns:
        tuple: ``(rows, cols)``. 1 x 1 when the area fits on one page.
    """
    if width_m <= 0 or height_m <= 0:
        raise ValueError("対象範囲の大きさが 0 です。")
    map_w, map_h = map_size_mm(paper, landscape, margin)
    if overlap >= min(map_w, map_h):
        raise ValueError("のりしろが地図より大きくなっています。")
    tile_w, tile_h = map_w / 1000.0 * scale, map_h / 1000.0 * scale
    step_w, step_h = tile_w - overlap / 1000.0 * scale, tile_h - overlap / 1000.0 * scale
    return _count(height_m, tile_h, step_h), _count(width_m, tile_w, step_w)


def page_extents(
    extent, scale, paper="A4", landscape=False, margin=MARGIN_MM, overlap=OVERLAP_MM
):
    """Ground rectangle of every page, row by row from the top left.

    The first page has its top left corner on the top left corner of ``extent``
    ``(xmin, ymin, xmax, ymax)`` (metres). Later pages follow to the right and downward,
    overlapping by the margin strip; whatever is left over falls beyond the right and
    bottom edges of the last column and row. The scale never changes. An area that
    fits on one page is placed the same way (top left, not centred).

    Returns:
        list: ``[(row, col, (xmin, ymin, xmax, ymax)), ...]`` with 1-based row/col.
    """
    xmin, ymin, xmax, ymax = extent
    rows, cols = plan_pages(xmax - xmin, ymax - ymin, scale, paper, landscape, margin, overlap)
    map_w, map_h = map_size_mm(paper, landscape, margin)
    tile_w, tile_h = map_w / 1000.0 * scale, map_h / 1000.0 * scale
    step_w, step_h = tile_w - overlap / 1000.0 * scale, tile_h - overlap / 1000.0 * scale
    pages = []
    for row in range(rows):
        for col in range(cols):
            x0 = xmin + col * step_w
            y1 = ymax - row * step_h
            pages.append((row + 1, col + 1, (x0, y1 - tile_h, x0 + tile_w, y1)))
    return pages


def page_label(number, total, row, col):
    """Text such as ``1/4 (R1-C1)``."""
    return f"{number}/{total} (R{row}-C{col})"


def plan_text(rows, cols):
    """Text such as ``予定: 2 枚（縦 1 × 横 2）``."""
    return f"予定: {rows * cols} 枚（縦 {rows} × 横 {cols}）"


def needs_confirmation(rows, cols):
    return rows * cols > CONFIRM_ABOVE


def resolve_print_area(dem_layer=None, extent=None, view=None):
    """The ground area to print, as ``((xmin, ymin, xmax, ymax), crs)`` in metres.

    Uses ``extent`` ``(QgsRectangle, authid)`` if given, else the whole DEM, else
    ``view`` ``(QgsRectangle, QgsCoordinateReferenceSystem)`` (the map view).
    A geographic source is converted to the DEM's metre CRS, or the local UTM zone,
    so that page counts and scales are right.

    Returns:
        tuple | None: None when there is nothing usable.
    """
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

    from .utils import compute_utm_crs, working_crs

    if dem_layer is not None and dem_layer.isValid():
        crs = working_crs(dem_layer)
        if extent is not None:
            rect, source = extent[0], QgsCoordinateReferenceSystem(extent[1])
        else:
            rect, source = dem_layer.extent(), dem_layer.crs()
    elif view is not None:
        rect, source = view
        if not source.isValid():
            return None
        crs = source
        if source.isGeographic():
            crs = compute_utm_crs(rect.center().x(), rect.center().y())
    else:
        return None
    if source != crs:
        rect = QgsCoordinateTransform(source, crs, QgsProject.instance()).transformBoundingBox(rect)
    if rect.isEmpty():
        return None
    return (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()), crs


def layout_name(paper, landscape, scale):
    return f"ルートマップ {paper}{'横' if landscape else '縦'} 1:{scale:,}"


def create_print_layout(
    project, extent, crs, paper="A4", landscape=False, scale=5000, name=None, layers=None
):
    """Build a layout with one page per tile and register it in the project.

    Args:
        project (QgsProject): Project whose layers are drawn and that gets the layout.
        extent (tuple): ``(xmin, ymin, xmax, ymax)`` in ``crs`` (metres).
        crs (QgsCoordinateReferenceSystem): Projected CRS of ``extent``. The map
            items use it, whatever the project CRS is, so the scale is exact.
        paper (str): ``A4``, ``B4`` or ``A3``.
        landscape (bool): Page orientation.
        scale (int): Scale denominator.
        name (str, optional): Layout name; a number is added if it exists.
        layers (list, optional): Layers every map item draws, fixed in the layout
            (front first, like the layer tree). ``None`` follows the visible
            layers; an empty list is an error.

    Returns:
        QgsPrintLayout: The registered layout.
    """
    from qgis.core import (
        QgsLayoutItemLabel,
        QgsLayoutItemMap,
        QgsLayoutItemPage,
        QgsLayoutItemPicture,
        QgsLayoutItemScaleBar,
        QgsLayoutPoint,
        QgsLayoutSize,
        QgsPrintLayout,
        QgsRectangle,
        QgsUnitTypes,
    )
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QColor, QFont

    if layers is not None and not layers:
        raise ValueError("印刷するレイヤが 1 つも指定されていません。")
    if not crs.isValid() or crs.isGeographic():
        raise ValueError("印刷レイアウトには、メートル単位の投影座標系が必要です。")
    pages = page_extents(extent, scale, paper, landscape)
    total = len(pages)
    page_w, page_h = page_size_mm(paper, landscape)
    map_w, map_h = map_size_mm(paper, landscape)

    fixed_layers = None if layers is None else layer_select.order_like_tree(project, layers)
    manager = project.layoutManager()
    base = name or layout_name(paper, landscape, scale)
    final, number = base, 2
    while manager.layoutByName(final) is not None:
        final, number = f"{base} ({number})", number + 1
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(final)
    collection = layout.pageCollection()
    collection.page(0).setPageSize(QgsLayoutSize(page_w, page_h, QgsUnitTypes.LayoutMillimeters))
    for _ in range(total - 1):
        page = QgsLayoutItemPage(layout)
        page.setPageSize(QgsLayoutSize(page_w, page_h, QgsUnitTypes.LayoutMillimeters))
        collection.addPage(page)

    def place(item, index, x, y, w, h):
        point = collection.pagePositionToLayoutPosition(
            index, QgsLayoutPoint(x, y, QgsUnitTypes.LayoutMillimeters)
        )  # a QPointF in layout units (mm)
        item.attemptMove(QgsLayoutPoint(point.x(), point.y(), QgsUnitTypes.LayoutMillimeters))
        item.attemptResize(QgsLayoutSize(w, h, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(item)

    for index, (row, col, rect) in enumerate(pages):
        map_item = QgsLayoutItemMap(layout)
        place(map_item, index, MARGIN_MM, MARGIN_MM, map_w, map_h)
        map_item.setCrs(crs)
        map_item.setExtent(QgsRectangle(*rect))
        map_item.setScale(float(scale))
        if fixed_layers is not None:
            map_item.setLayers(fixed_layers)
            map_item.setKeepLayerSet(True)
        map_item.setFrameEnabled(True)
        map_item.setFrameStrokeWidth(_mm(0.2))
        map_item.setFrameStrokeColor(QColor("#666666"))

        label = QgsLayoutItemLabel(layout)
        label.setText(f"{page_label(index + 1, total, row, col)}    1:{scale:,}")
        label.setFont(QFont("Yu Gothic", 8))
        label.setFontColor(QColor("#444444"))
        label.setHAlign(Qt.AlignRight)
        label.setVAlign(Qt.AlignVCenter)
        place(label, index, MARGIN_MM, 2.0, map_w, 6.0)

        bar = QgsLayoutItemScaleBar(layout)
        bar.setLinkedMap(map_item)
        bar.setStyle("Single Box")
        bar.setUnits(QgsUnitTypes.DistanceMeters)
        bar.setNumberOfSegmentsLeft(0)
        bar.setNumberOfSegments(2)
        bar.setUnitsPerSegment(scale / 1000.0 * 10.0)  # 10 mm on paper per segment
        bar.setUnitLabel("m")
        bar.setBackgroundEnabled(True)
        bar.setBackgroundColor(QColor("white"))
        place(bar, index, MARGIN_MM + 2.0, page_h - MARGIN_MM - 14.0, 50.0, 12.0)

        arrow = QgsLayoutItemPicture(layout)
        arrow.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
        arrow.setLinkedMap(map_item)
        place(arrow, index, MARGIN_MM + map_w - 12.0, MARGIN_MM + 2.0, 10.0, 10.0)

    manager.addLayout(layout)
    return layout


def _mm(value):
    from qgis.core import QgsLayoutMeasurement, QgsUnitTypes

    return QgsLayoutMeasurement(value, QgsUnitTypes.LayoutMillimeters)
