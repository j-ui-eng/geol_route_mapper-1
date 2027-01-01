# -*- coding: utf-8 -*-
"""Basemap generation from a DEM: contours, streams (``streams.py``), and the roads from ``roads.py``.

The style is pale grey, for a black-and-white print that is written on by hand.
"""

import atexit
import gc
import os
import shutil
import sys
import tempfile
import time
import types
import uuid
from dataclasses import dataclass, replace

from osgeo import gdal, ogr, osr
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsRasterLayer,
    QgsLineSymbol,
    QgsPalLayerSettings,
    QgsProject,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor

from .fonts import map_font
from .dem import check_dem, fill_nodata, mosaic_dems, with_exact_range
from .persistence import outputs_dir, persist_layers, safe_stem, scratch_copies
from .roads import fetch_osm_roads, set_credit
from .streams import (
    STREAM_MIN_SLOPE,
    STREAM_THRESHOLD_HA,
    StreamSizeError,
    check_stream_size,
    extract_streams,
)
from .structure_modeler import clip_dem_to_extent
from .trials import default_trials_dir
from . import layer_select, trial_groups
from .utils import crs_text, ensure_projected_dem, log_info

BASEMAP_GROUP_NAME = trial_groups.BASEMAP_NAME
# Replaced on regeneration: the earlier two-group layout and its Japanese names.
LEGACY_BASEMAP_GROUP_NAMES = (
    "Basemap_Contours_Only",
    "Basemap_Streams_Roads",
    "ベースマップ_等高線のみ",
    "ベースマップ_沢・道入り",
)

# Pale grey styles for black-and-white printing and hand notes.
INDEX_COLOUR, INDEX_WIDTH = "#666666", 0.30
MAIN_COLOUR, MAIN_WIDTH = "#999999", 0.18
AUX_COLOUR, AUX_WIDTH = "#ADADAD", 0.08  # dark enough to survive a black-and-white print
LABEL_COLOUR = "#555555"
STREAM_COLOUR, STREAM_WIDTH = "#3FA9E0", 0.25  # light blue: told apart from contours and roads
STREAM_LAYER_NAME = "Streams"

# Each class of contour is a layer of its own, so it can be switched and restyled by hand.
ROLE_PROPERTY = "grm/contour_role"
ROLE_INDEX, ROLE_MAIN, ROLE_AUX = "index", "main", "aux"
ROLE_STYLES = {
    ROLE_INDEX: (INDEX_COLOUR, INDEX_WIDTH),
    ROLE_MAIN: (MAIN_COLOUR, MAIN_WIDTH),
    ROLE_AUX: (AUX_COLOUR, AUX_WIDTH),
}
# One colour can be chosen for all contours. Every class keeps that colour and
# differs by width and opacity; on white the default colour looks like the greys above.
DEFAULT_CONTOUR_COLOUR = INDEX_COLOUR
ROLE_OPACITY = {ROLE_INDEX: 1.0, ROLE_MAIN: 102 / 153, ROLE_AUX: 82 / 153}


def contour_styles(colour=None):
    """``{role: ("#RRGGBB", opacity)}``; None (or the default colour unchanged) keeps the greys."""
    base = QColor(str(colour or ""))
    if not base.isValid() or base.name().upper() == DEFAULT_CONTOUR_COLOUR:
        return {role: (style[0].upper(), 1.0) for role, style in ROLE_STYLES.items()}
    name = base.name().upper()
    return {role: (name, ROLE_OPACITY[role]) for role in ROLE_STYLES}


LABEL_NONE = "none"
LABEL_INDEX = "index"  # index contours only
LABEL_MAIN = "main"  # main contours and index contours
CONTOUR_LABEL_REPEAT_MM = 120.0


def index_expression(field_name, interval):
    """True for multiples of ``interval``, also when it is not a whole number."""
    ratio = f'"{field_name}" / {float(interval)!r}'
    return f"abs({ratio} - round({ratio})) < 0.000001"


def apply_contour_labels(
    contour_layer,
    field_name="ELEV",
    mode=LABEL_INDEX,
    repeat_distance_mm=CONTOUR_LABEL_REPEAT_MM,
    role=ROLE_INDEX,
):
    """Label the contours of one class with their elevation, repeated along each line.

    Args:
        contour_layer (QgsVectorLayer): Contour line layer of one class.
        field_name (str): Elevation attribute field name.
        mode (str): ``LABEL_NONE``, ``LABEL_INDEX`` (index contours only) or
            ``LABEL_MAIN`` (main and index contours).
        repeat_distance_mm (float): Distance between repeated labels on one line (mm).
        role (str): Which class the layer holds; auxiliary contours are never labelled.
    """
    labelled = {LABEL_INDEX: (ROLE_INDEX,), LABEL_MAIN: (ROLE_INDEX, ROLE_MAIN)}.get(mode, ())
    if role not in labelled:
        contour_layer.setLabelsEnabled(False)
        contour_layer.setLabeling(None)
        contour_layer.triggerRepaint()
        return

    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.9)
    buffer.setColor(QColor("#FFFFFF"))

    text_format = QgsTextFormat()
    text_format.setFont(map_font())
    text_format.setSize(8.0)
    text_format.setColor(QColor(LABEL_COLOUR))
    text_format.setBuffer(buffer)

    settings = QgsPalLayerSettings()
    settings.fieldName = (
        f'if("{field_name}" = round("{field_name}"), to_int("{field_name}"), '
        f'round("{field_name}", 2))'
    )
    settings.isExpression = True
    settings.setFormat(text_format)
    curved = (
        Qgis.LabelPlacement.Curved
        if hasattr(Qgis, "LabelPlacement")
        else QgsPalLayerSettings.Curved
    )
    settings.placement = curved
    settings.repeatDistance = float(repeat_distance_mm)
    try:
        settings.repeatDistanceUnit = Qgis.RenderUnit.Millimeters
    except AttributeError:  # QGIS < 3.30
        from qgis.core import QgsUnitTypes

        settings.repeatDistanceUnit = QgsUnitTypes.RenderMillimeters

    contour_layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    contour_layer.setLabelsEnabled(True)
    contour_layer.triggerRepaint()


def style_contour_layer(contour_layer, role=ROLE_INDEX, field_name="ELEV", label_mode=LABEL_INDEX, colour=None):
    """Give a layer holding one class of contour its line, labels and role mark.

    ``colour`` is the chosen contour colour (see ``contour_styles``); None keeps the greys.
    """
    width = ROLE_STYLES[role][1]
    colour, opacity = contour_styles(colour)[role]
    symbol = QgsLineSymbol.createSimple(
        {"color": colour, "width": f"{width:.2f}", "line_style": "solid"}
    )
    symbol.setOpacity(opacity)
    contour_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    contour_layer.setCustomProperty(ROLE_PROPERTY, role)
    apply_contour_labels(contour_layer, field_name=field_name, mode=label_mode, role=role)


def contour_classes(interval, index_interval, aux_interval=None, field_name="ELEV"):
    """``[(role, step in metres, OGR filter)]``, index first.

    Multiples of ``index_interval`` are index contours, other multiples of
    ``interval`` main contours, and the rest auxiliary ones. The remainder test
    tolerates floating-point error. A class that cannot hold a line is left out.
    """
    index = index_expression(field_name, index_interval)
    main = index_expression(field_name, interval)
    classes = [(ROLE_INDEX, index_interval, index)]
    if index_interval != interval:
        classes.append((ROLE_MAIN, interval, f"{main} AND NOT ({index})"))
    if aux_interval:
        classes.append((ROLE_AUX, aux_interval, f"NOT ({main}) AND NOT ({index})"))
    return classes


def contour_role(layer):
    """The contour class of a basemap layer, or "" for every other layer."""
    return str(layer.customProperty(ROLE_PROPERTY, "") or "") if layer is not None else ""


def print_contour_layers(project, layers, include):
    """The layers a layout map draws, with the auxiliary contours added or left out.

    ``layers`` None means "the visible ones". The auxiliary layer is hidden on
    screen, so with ``include`` it joins the list whenever another contour layer
    of its group is printed. Returns None (follow the canvas) when the project
    has no auxiliary layer.
    """
    root = project.layerTreeRoot()
    auxiliary = [l for l in project.mapLayers().values() if contour_role(l) == ROLE_AUX]
    if not auxiliary:
        return layers
    drawn = layer_select.visible_layers(project) if layers is None else list(layers)
    ids = {layer.id() for layer in drawn}
    drawn = [layer for layer in drawn if contour_role(layer) != ROLE_AUX]
    if not include:
        return drawn
    for layer in auxiliary:
        node = root.findLayer(layer.id())
        if node is None:
            continue
        siblings = [n.layerId() for n in node.parent().findLayers() if contour_role(n.layer())]
        if ids.intersection(i for i in siblings if i != layer.id()):
            drawn.append(layer)
    return drawn


def _run_contour(dem_path, interval, field_name, out_path, tolerance=0.0):
    """Contour lines straight from the GDAL API (no Processing round trip).

    Vertices are thinned in the same pass (``tolerance`` in map units): redrawing a
    1 m DEM gets about 15 times faster, and the line moves by less than the
    tolerance. Levels are multiples of ``interval``. The elevation range is not read from
    stored statistics (``with_exact_range`` replaces them), so a stale ``.aux.xml``
    cannot drop contours.
    """
    vrt = with_exact_range(dem_path)
    try:
        return _contour_from_vrt(vrt, interval, field_name, out_path, tolerance)
    finally:  # the VRT is only an input of this run
        shutil.rmtree(os.path.dirname(vrt), ignore_errors=True)


def _contour_from_vrt(vrt_path, interval, field_name, out_path, tolerance):
    """The contour run of ``_run_contour`` on the exact-range VRT ``vrt_path``."""
    source = gdal.Open(vrt_path)
    if source is None:
        raise RuntimeError(f"DEM を読めません: {vrt_path}")
    band = source.GetRasterBand(1)
    srs = osr.SpatialReference()
    if source.GetProjection():
        srs.ImportFromWkt(source.GetProjection())
    scratch = ogr.GetDriverByName("Memory").CreateDataSource("")
    lines = scratch.CreateLayer("contours", srs=srs, geom_type=ogr.wkbLineString)
    lines.CreateField(ogr.FieldDefn(field_name, ogr.OFTReal))
    options = [f"LEVEL_INTERVAL={interval!r}", "LEVEL_BASE=0", "ELEV_FIELD=0"]
    nodata = band.GetNoDataValue()
    if nodata is not None:
        options.append(f"NODATA={nodata!r}")
    if gdal.ContourGenerateEx(band, lines, options=options) != 0:
        raise RuntimeError("等高線を作れませんでした。")
    target = ogr.GetDriverByName("GPKG").CreateDataSource(out_path)
    layer = target.CreateLayer("contours", srs=srs, geom_type=ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn(field_name, ogr.OFTReal))
    layer.StartTransaction()
    for feature in lines:
        geometry = feature.GetGeometryRef()
        if tolerance > 0 and geometry is not None:
            geometry = geometry.SimplifyPreserveTopology(tolerance)
        out = ogr.Feature(layer.GetLayerDefn())
        out.SetField(0, feature.GetField(0))
        out.SetGeometry(geometry)
        layer.CreateFeature(out)
    layer.CommitTransaction()
    target.FlushCache()
    layer = target = lines = scratch = source = None  # close the files
    return out_path


def generate_contours(
    dem_layer,
    interval=10.0,
    index_interval=50.0,
    output_path=None,
    field_name="ELEV",
    label_mode=LABEL_INDEX,
    aux_interval=None,
    detailed=False,
    colour=None,
):
    """Generate contour layers from a DEM into a physical GeoPackage with the GDAL contour API.

    One ``gdal.ContourGenerateEx`` run at the smallest interval, then one layer per
    class over the same file, each showing its own lines.

    Args:
        dem_layer (QgsRasterLayer): Input DEM layer.
        interval (float): Main contour interval (default 10 m).
        index_interval (float): Index contour interval (default 50 m).
        output_path (str, optional): Output ``.gpkg`` path; temporary ``.gpkg`` if omitted.
        field_name (str): Attribute field name for elevation.
        label_mode (str): Elevation label mode.
        aux_interval (float, optional): Auxiliary contour interval, or None for none.
        detailed (bool): Keep every vertex of the contour run (no thinning): finer
            lines, slower to draw.
        colour (str, optional): Chosen contour colour; None keeps the greys.

    Returns:
        list[QgsVectorLayer]: Styled layers, index contours first (the top of the tree).
    """
    base = float(aux_interval) if aux_interval else float(interval)
    if aux_interval and not (0 < aux_interval < interval):
        raise ValueError("補助曲線の間隔は、主曲線の間隔より小さくしてください。")
    if index_interval < interval:
        raise ValueError("計曲線の間隔は、主曲線の間隔以上にしてください。")
    if output_path:
        out_target = output_path
        os.makedirs(os.path.dirname(os.path.abspath(out_target)), exist_ok=True)
    else:
        tmp_dir = tempfile.mkdtemp(prefix="geol_contours_")
        out_target = os.path.join(tmp_dir, f"contours_{base:g}m.gpkg")

    # Half a pixel, and never more than 1 m; none for detailed lines.
    tolerance = 0.0 if detailed else min(0.5 * dem_layer.rasterUnitsPerPixelX(), 1.0)
    out = _run_contour(dem_layer.source(), base, field_name, out_target, tolerance)
    layers = []
    for role, step, expression in contour_classes(interval, index_interval, aux_interval, field_name):
        name = f"Contours_{step:g}m"
        layer = QgsVectorLayer(out, name, "ogr")
        if not layer.isValid() or not layer.setSubsetString(expression):
            raise RuntimeError(f"Failed to load generated contour layer from {out}")
        style_contour_layer(layer, role, field_name=field_name, label_mode=label_mode, colour=colour)
        layers.append(layer)
    return layers


def generate_streams(
    dem_layer,
    threshold_ha=STREAM_THRESHOLD_HA,
    min_slope=STREAM_MIN_SLOPE,
    output_path=None,
    allow_large=False,
):
    """Stream lines of a metre-based DEM as a styled ``Streams`` layer (None when there are none).

    Args:
        dem_layer (QgsRasterLayer): Projected DEM layer.
        threshold_ha (float): Smallest catchment area of a stream (ha).
        min_slope (float): Cells flatter than this (degrees) get no stream; 0 keeps all.
        output_path (str, optional): Output ``.gpkg``; temporary if omitted.
        allow_large (bool): Run even over ``streams.MAX_STREAM_CELLS`` cells.
    """
    if output_path:
        out = output_path
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    else:
        out = os.path.join(tempfile.mkdtemp(prefix="geol_streams_"), "streams.gpkg")
    count = extract_streams(
        dem_layer.source(), out, threshold_ha=threshold_ha, min_slope=min_slope, allow_large=allow_large
    )
    log_info(f"Streams: {count} lines (>= {threshold_ha:g} ha, >= {min_slope:g} deg)")
    if count == 0:
        if not output_path:
            _remove_folders({os.path.dirname(out)})
        return None
    layer = QgsVectorLayer(f"{out}|layername=streams", STREAM_LAYER_NAME, "ogr")
    if not layer.isValid():
        raise RuntimeError(f"沢のレイヤを読み込めません: {out}")
    symbol = QgsLineSymbol.createSimple(
        {"color": STREAM_COLOUR, "width": f"{STREAM_WIDTH:.2f}", "line_style": "solid"}
    )
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    return layer


def basemap_group_name(label=None):
    """``Basemap_<label>`` for a survey area, or ``Basemap`` without one."""
    label = (label or "").strip()
    return trial_groups.BASEMAP_PREFIX + label if label else BASEMAP_GROUP_NAME


def create_basemap_groups(contour_layers, road_layer=None, project=None, stream_layer=None, name=None):
    """Register the layers in one basemap group of the layer tree.

    Top to bottom: roads, streams, index, main and auxiliary contours; the auxiliary ones
    start switched off (print layouts add them). Without ``name`` the group is
    'Basemap': a previous one (including the older two-group layout) is replaced,
    and its layers are removed from the project so that none stay behind unseen.
    The group goes below trials and imported data, above any background map such
    as GSI tiles. A ``name`` such as 'Basemap_<area>' replaces only the group of
    that name, in its place, and leaves the other basemaps alone.

    Returns:
        QgsLayerTreeGroup: The created group.
    """
    proj = project or QgsProject.instance()
    root = proj.layerTreeRoot()
    group_shown, layer_shown, place = None, {}, None
    if name and name != BASEMAP_GROUP_NAME:
        replaced = (name,)
    else:
        name, replaced = BASEMAP_GROUP_NAME, (BASEMAP_GROUP_NAME,) + LEGACY_BASEMAP_GROUP_NAMES
    for old_name in replaced:
        existing = root.findGroup(old_name)
        if existing is not None:
            if group_shown is None:  # the person's choice survives a new run
                group_shown = existing.itemVisibilityChecked()
            for node in existing.findLayers():
                layer_shown.setdefault(node.name(), node.itemVisibilityChecked())
            proj.removeMapLayers([node.layerId() for node in existing.findLayers()])
            parent = existing.parent()
            if name != BASEMAP_GROUP_NAME:  # an area's basemap keeps its place
                place = (parent, parent.children().index(existing))
            parent.removeChildNode(existing)  # also when it was moved into another group

    if place is not None:
        group = place[0].insertGroup(place[1], name)
    else:
        group = trial_groups.add_basemap_group(root, name)
    if road_layer is not None:
        set_credit(road_layer)
    for layer in (road_layer, stream_layer, *contour_layers):
        if layer is not None and layer.isValid():
            proj.addMapLayer(layer, False)
            node = group.addLayer(layer)
            shown = layer_shown.get(layer.name(), contour_role(layer) != ROLE_AUX)
            node.setItemVisibilityChecked(shown)
    if group_shown is not None:
        group.setItemVisibilityChecked(group_shown)
    return group


class StepClock:
    """How long each step of a long operation took."""

    def __init__(self, now=time.perf_counter):
        self._now = now
        self._last = now()
        self.steps = []

    def lap(self, name):
        """Record the time since the previous lap under ``name``."""
        current = self._now()
        self.steps.append((name, current - self._last))
        self._last = current

    def text(self):
        """Steps that took at least 0.1 s, then the total."""
        parts = [f"{name} {seconds:.1f}" for name, seconds in self.steps if seconds >= 0.1]
        total = sum(seconds for _, seconds in self.steps)
        return " / ".join([*parts, f"計 {total:.1f} 秒"])


@dataclass
class BasemapOptions:
    """What the basemap contains. Everything else uses the default style."""

    index_interval: float = 50.0
    contour_interval: float = 10.0  # main contours
    aux_interval: float = 1.0
    aux_enabled: bool = True
    detailed_contours: bool = False  # keep every vertex (no thinning)
    label_mode: str = LABEL_INDEX
    contour_colour: str = DEFAULT_CONTOUR_COLOUR
    fetch_roads: bool = True
    prefer_gsi: bool = True
    streams: bool = False  # off: the basemap is the same as without the option
    stream_threshold: float = STREAM_THRESHOLD_HA  # catchment area (ha)
    stream_min_slope: float = STREAM_MIN_SLOPE  # degrees
    stream_allow_large: bool = False  # streams over ``streams.MAX_STREAM_CELLS`` cells
    group_label: str = ""  # a survey area as listed ("name" or "name（共有）"): ``Basemap_<label>``


@dataclass
class BasemapResult:
    roads_missing: bool = False
    timing: str = ""
    streams_missing: bool = False  # streams were asked for but none was found
    streams_skipped: int = 0  # cells of a range too large for streams, when the person left them out
    stream_limit: int = 0  # the cell limit at that time
    group_name: str = BASEMAP_GROUP_NAME


SCRATCH_PREFIXES = ("geol_contours_", "geol_streams_", "geol_roads_")
# Rasters of a scratch basemap. An empty folder goes at once; one with files (the DEM
# layers read them) is kept here and removed when the project is cleared.
SCRATCH_RASTER_PREFIX = "geol_scratch_"
# The work folders of a run. ``release_temp_folder`` removes one when no layer reads it,
# and one that is still locked then is kept with the scratch rasters.
REMOVABLE_PREFIXES = (SCRATCH_RASTER_PREFIX, *SCRATCH_PREFIXES, "geol_clip_", "geol_hyp_", "geol_comp_")
# QGIS deletes the plugin's modules when the plugin is switched off and imports them
# again when it is switched on, so the kept folders and the one connection that removes
# them live in a module of their own, which QGIS does not unload (it has no file).
_CLEANUP_STATE = "_{}_scratch_cleanup".format(__name__.split(".")[0])


def _cleanup_state():
    state = sys.modules.get(_CLEANUP_STATE)
    if state is None:
        state = types.ModuleType(_CLEANUP_STATE, "Kept temporary folders and the slot that removes them.")
        state.folders, state.slot, state.signal = set(), None, None
        sys.modules[_CLEANUP_STATE] = state
    return state


_scratch_rasters = _cleanup_state().folders


def _is_removable_folder(folder):
    """True only for a folder of ``REMOVABLE_PREFIXES`` right in the temporary folder: one this plugin made."""
    real = os.path.realpath(folder)
    temp = os.path.realpath(tempfile.gettempdir())
    return (
        os.path.normcase(os.path.dirname(real)) == os.path.normcase(temp)
        and os.path.basename(real).startswith(REMOVABLE_PREFIXES)
        and os.path.isdir(real)
    )


def _is_read_by_a_layer(folder):
    """True while a layer of the project reads a file in ``folder``."""
    root = os.path.normcase(os.path.realpath(folder)) + os.sep
    return any(
        os.path.normcase(os.path.realpath(layer.source().split("|")[0])).startswith(root)
        for layer in QgsProject.instance().mapLayers().values()
    )


def _remove_unread(folder):
    """Remove ``folder`` unless a layer reads it. One that is still locked stays: no error."""
    if _is_removable_folder(folder) and not _is_read_by_a_layer(folder):
        shutil.rmtree(folder, ignore_errors=True)


def _settle_scratch_folder(folder):
    """Remove a scratch raster folder at once when it is empty, else keep it for ``remove_scratch_rasters``.

    Its DEM layers may join the project only after this call, so a folder with files is kept.
    """
    if not _is_removable_folder(folder):
        return
    if os.listdir(folder):
        _scratch_rasters.add(os.path.realpath(folder))
    else:
        shutil.rmtree(folder, ignore_errors=True)


def release_temp_folder(folder):
    """Remove a work folder whose files are no longer needed.

    One that a layer reads, or that is still locked, is kept and tried again by
    ``remove_scratch_rasters``. Folders this plugin did not make are left alone.
    """
    if not _is_removable_folder(folder):
        return
    gc.collect()
    _remove_unread(folder)
    if os.path.isdir(folder):
        _scratch_rasters.add(os.path.realpath(folder))


def remove_scratch_rasters():
    """Remove the kept folders; called when the project is cleared, as no layer reads them then.

    A folder still locked is tried once more from the event loop: QGIS may delete the layers
    only there. One locked even then stays in the list and is tried again next time.
    """
    if not _scratch_rasters:
        return
    gc.collect()
    _sweep_kept_folders()
    if _scratch_rasters:
        QTimer.singleShot(0, _sweep_kept_folders)


def _sweep_kept_folders():
    for folder in sorted(_scratch_rasters):
        _remove_unread(folder)
        if not _is_removable_folder(folder):
            _scratch_rasters.discard(folder)


def connect_scratch_cleanup():
    """Run ``remove_scratch_rasters`` whenever the project is cleared, also after the plugin is off.

    Connected to the project itself, not to the dock: the dock lets go of the project when
    the plugin is unloaded, and the slot touches nothing of it. Called on every load; there
    is only ever one connection, that of the module loaded last.
    """
    state = _cleanup_state()
    if state.slot is remove_scratch_rasters:
        return
    _stop_scratch_cleanup()
    signal = QgsProject.instance().cleared
    signal.connect(remove_scratch_rasters)
    state.slot, state.signal = remove_scratch_rasters, signal


def _stop_scratch_cleanup():
    """Disconnect the cleanup. Also when Python stops: no Python slot is left on the project."""
    state = _cleanup_state()
    if state.slot is not None:
        try:
            state.signal.disconnect(state.slot)
        except (TypeError, RuntimeError):  # already gone
            pass
    state.slot = state.signal = None


atexit.register(_stop_scratch_cleanup)


def _scratch_folders(layers):
    """Temporary folders of this plugin that hold the files of ``layers`` (before they are saved)."""
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    folders = set()
    for layer in layers:
        if layer is None:
            continue
        folder = os.path.dirname(os.path.realpath(layer.source().split("|")[0]))
        if (
            os.path.normcase(os.path.dirname(folder)) == temp
            and os.path.basename(folder).startswith(SCRATCH_PREFIXES)
        ):
            folders.add(folder)
    return folders


def _remove_folders(folders):
    """``release_temp_folder`` for each of ``folders``."""
    for folder in folders:
        release_temp_folder(folder)


def generate_basemap(proj_dem, options, folder, iface=None, road_picker=None):
    """Make the basemap layers for a metre-based DEM and register the ``Basemap`` group.

    ``proj_dem`` should already be cut to the target range: contours of a large
    DEM are what takes the time. ``road_picker`` returns a local road file path
    ("" when the user cancels, which only skips the roads). ``folder`` None makes
    the layers as scratch (memory) layers, written to no file.
    """
    clock = StepClock()
    if folder is not None:
        os.makedirs(folder, exist_ok=True)
    contours = generate_contours(
        proj_dem,
        interval=options.contour_interval,
        index_interval=options.index_interval,
        label_mode=options.label_mode,
        aux_interval=options.aux_interval if options.aux_enabled else None,
        detailed=options.detailed_contours,
        colour=options.contour_colour,
    )
    clock.lap("等高線")
    streams = None
    if options.streams:
        streams = generate_streams(
            proj_dem,
            threshold_ha=options.stream_threshold,
            min_slope=options.stream_min_slope,
            allow_large=options.stream_allow_large,
        )
        clock.lap("沢")
    roads = None
    if options.fetch_roads:
        roads = fetch_osm_roads(
            proj_dem,
            timeout=15,
            iface=iface,
            fallback_file_picker=road_picker,
            gsi_fallback=True,
            prefer_gsi=options.prefer_gsi,
        )
    clock.lap("道路")
    made = [*contours, streams, roads]
    scratch = _scratch_folders(made)
    label = (options.group_label or "").strip()
    stem = safe_stem(f"basemap_{label}") if label else "basemap"
    kept = scratch_copies(made) if folder is None else persist_layers(made, folder, stem)
    saved = {layer.name(): layer for layer in kept}
    kept = None
    contours = [saved[layer.name()] for layer in contours]
    roads = None if roads is None else saved.get(roads.name())
    streams = None if streams is None else saved.get(streams.name())
    made = None  # let go of the scratch files before their folders are removed
    _remove_folders(scratch)
    group = create_basemap_groups(
        contours, road_layer=roads, stream_layer=streams, name=basemap_group_name(options.group_label)
    )
    clock.lap("保存と表示")
    log_info(f"Basemap timing: {clock.text()}")
    return BasemapResult(
        roads_missing=options.fetch_roads and roads is None,
        timing=clock.text(),
        streams_missing=options.streams and streams is None,
        group_name=group.name(),
    )


def clip_layer(proj_dem, extent):
    """Temporary DEM layer cut to ``extent`` = ``(QgsRectangle, crs authid)``."""
    rect, authid = extent
    rect = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem(authid), proj_dem.crs(), QgsProject.instance()
    ).transformBoundingBox(rect)
    path = os.path.join(tempfile.mkdtemp(prefix="geol_clip_"), "dem_clip.tif")
    clip_dem_to_extent(
        proj_dem.source(),
        [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()],
        path,
    )
    layer = QgsRasterLayer(path, f"{proj_dem.name()}_clip")
    if not layer.isValid():
        raise RuntimeError("切り抜いた DEM を読み込めません。")
    return layer


def remember_basemap_extent(proj_dem):
    """Keep the extent of the last basemap with the project (Tab 3 can reuse it)."""
    rect = proj_dem.extent()
    QgsProject.instance().writeEntry(
        "geol_route_mapper",
        "basemap_extent",
        f"{rect.xMinimum()},{rect.yMinimum()},{rect.xMaximum()},{rect.yMaximum()},"
        f"{crs_text(proj_dem.crs())}",
    )


@dataclass
class BasemapRun:
    """What ``build_basemap`` made: the result, the DEM it used, and the filled copy."""

    result: BasemapResult
    dem: object
    filled_dem: object = None  # the ``_filled`` layer when the fill changed the DEM
    mosaic_dem: object = None  # the joined DEM when other DEMs were joined to it


def _extent_bounds(extent, crs):
    """``(xmin, ymin, xmax, ymax)`` of ``extent`` ``(QgsRectangle, authid)`` in ``crs``."""
    rect, authid = extent
    rect = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem(authid), crs, QgsProject.instance()
    ).transformBoundingBox(rect)
    return (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())


def join_dems(proj_dem, extra_dems, folder, extent=None):
    """``proj_dem`` joined with the ``extra_dems`` layers, as a new layer (None: nothing to join).

    Only the part inside ``extent`` (plus two cells) is joined when it is given.
    """
    extras = [
        layer.source()
        for layer in extra_dems or []
        if layer is not None and layer.isValid() and layer.source() != proj_dem.source()
    ]
    if not extras:
        return None
    if folder is None:
        raise ValueError("DEM をつなげるには出力フォルダ（folder）の指定が必要です。")
    bounds = None if extent is None else _extent_bounds(extent, proj_dem.crs())
    output = os.path.join(folder, f"DEM_mosaic_{uuid.uuid4().hex[:6]}.tif")
    if mosaic_dems(proj_dem.source(), extras, output, bounds=bounds) != output:
        return None
    layer = QgsRasterLayer(output, "DEM_mosaic")
    if not layer.isValid():
        raise RuntimeError(f"つなげた DEM を読み込めません: {output}")
    return layer


def build_basemap(
    dem,
    options,
    fill_distance=None,
    extent=None,
    road_picker=None,
    iface=None,
    folder=None,
    extra_dems=None,
    scratch=False,
    confirm_large_streams=None,
):
    """The whole basemap run, shared by the panel and the Python API.

    Order: check the DEM, fill NoData (if ``fill_distance``), project to metres,
    join the ``extra_dems`` layers to it (if any), cut to ``extent``
    ``(QgsRectangle, authid)``, check the size for the streams, then
    ``generate_basemap``. Never opens a dialog; ``road_picker`` is the only way
    a file is asked for, and ``confirm_large_streams(cells)`` (True: make them,
    False: leave out only the streams) the only way to go on with streams over
    ``streams.MAX_STREAM_CELLS`` cells.
    ``scratch`` makes the vector layers as memory layers; the rasters (filled and
    joined DEMs) then go to a new temporary folder instead of ``folder``, removed at
    once when nothing was written to it, else by ``remove_scratch_rasters``.

    Returns:
        BasemapRun. When ``confirm_large_streams`` says no, the basemap is made
        without the streams, and ``result.streams_skipped`` holds the cells.

    Raises:
        ValueError: The DEM cannot be used (Japanese message with the next step).
        streams.StreamSizeError: Streams over the limit, without ``confirm_large_streams``
            or ``options.stream_allow_large``.
    """
    check_dem(dem)
    if scratch:
        folder = tempfile.mkdtemp(prefix=SCRATCH_RASTER_PREFIX)
    else:
        folder = folder or outputs_dir(default_trials_dir())
        os.makedirs(folder, exist_ok=True)
    clipped = None  # the DEM cut to the range: read only during the run
    try:
        source, filled = dem, None  # ``source`` stays the layer the person chose
        if fill_distance:
            used = fill_nodata(dem, fill_distance, output_dir=folder, iface=iface)
            if used is not dem:
                filled = dem = used
        proj_dem = ensure_projected_dem(dem, iface=iface)
        mosaic = join_dems(proj_dem, extra_dems, folder, extent)
        if mosaic is not None:
            proj_dem = mosaic
        if extent is not None:
            proj_dem = clipped = clip_layer(proj_dem, extent)
        skipped = None
        if options.streams and not options.stream_allow_large:
            # Before the contours, so that no basemap layer is made when the run stops here.
            cells = proj_dem.width() * proj_dem.height()
            try:
                check_stream_size(cells)
            except StreamSizeError as exc:
                if confirm_large_streams is None:
                    raise
                if confirm_large_streams(cells):
                    options = replace(options, stream_allow_large=True)
                else:
                    options = replace(options, streams=False)
                    skipped = exc
        result = generate_basemap(proj_dem, options, None if scratch else folder, iface, road_picker)
        if skipped is not None:
            result.streams_skipped, result.stream_limit = skipped.cells, skipped.limit
        remember_basemap_extent(proj_dem)
    finally:
        if scratch:  # done or failed: an empty folder goes now, one with files when the project is cleared
            _settle_scratch_folder(folder)
        if clipped is not None:
            clip_folder = os.path.dirname(clipped.source())
            clipped = proj_dem = None  # let go of the file before its folder goes
            release_temp_folder(clip_folder)
    return BasemapRun(result=result, dem=source, filled_dem=filled, mosaic_dem=mosaic)
