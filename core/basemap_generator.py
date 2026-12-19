# -*- coding: utf-8 -*-
"""Basemap generation from DEM: contours, hillshade, and roads (GSI, OSM or a local file).

The style is pale grey, for a black-and-white print that is written on by hand.
"""

import json
import math
import os
import tempfile
from dataclasses import dataclass
import urllib.error
import urllib.parse
import urllib.request

import processing
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsLineSymbol,
    QgsPalLayerSettings,
    QgsProject,
    QgsReferencedRectangle,
    QgsRasterLayer,
    QgsRuleBasedLabeling,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

from .contour_input import with_exact_range
from .gsi_roads import fetch_gsi_roads
from .persistence import persist_layers, unused_path
from .road_credit import set_credit
from .timing import StepClock
from .utils import log_error, log_info, notify_user

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
OVERPASS_ENDPOINT = OVERPASS_ENDPOINTS[0]
MAX_RECOMMENDED_AREA_KM2 = 200.0

BASEMAP_GROUP_NAME = "Basemap"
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
AUX_COLOUR, AUX_WIDTH = "#C8C8C8", 0.08
LABEL_COLOUR = "#555555"
HILLSHADE_OPACITY = 0.18
ROAD_CASING_COLOUR, ROAD_CASING_WIDTH, ROAD_CASING_OPACITY = "#666666", 0.9, 0.8
ROAD_CORE_COLOUR, ROAD_CORE_WIDTH = "#FFFFFF", 0.45


LOCAL_ROAD_FILE_FILTER = (
    "Vector Files (*.geojson *.json *.gml *.gpkg *.shp *.fgb);;All Files (*)"
)
LOCAL_ROAD_FORMATS_TEXT = "GeoJSON / GML / GeoPackage / Shapefile / FlatGeobuf"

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
    index_interval=50.0,
    field_name="ELEV",
    mode=LABEL_INDEX,
    repeat_distance_mm=CONTOUR_LABEL_REPEAT_MM,
    main_interval=10.0,
):
    """Label contours with their elevation, repeated along each line.

    Args:
        contour_layer (QgsVectorLayer): Contour line layer.
        index_interval (float): Index contour interval (used when ``mode`` is index).
        field_name (str): Elevation attribute field name.
        mode (str): ``LABEL_NONE``, ``LABEL_INDEX`` (index contours only) or ``LABEL_MAIN``.
        main_interval (float): Main contour interval (used when ``mode`` is main).
        repeat_distance_mm (float): Distance between repeated labels on one line (mm).
    """
    if mode == LABEL_NONE:
        contour_layer.setLabelsEnabled(False)
        contour_layer.setLabeling(None)
        contour_layer.triggerRepaint()
        return

    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.9)
    buffer.setColor(QColor("#FFFFFF"))

    text_format = QgsTextFormat()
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

    root = QgsRuleBasedLabeling.Rule(None)
    rule = QgsRuleBasedLabeling.Rule(settings)
    if mode == LABEL_INDEX:
        rule.setFilterExpression(index_expression(field_name, index_interval))
    elif mode == LABEL_MAIN:
        rule.setFilterExpression(index_expression(field_name, main_interval))
    root.appendChild(rule)
    contour_layer.setLabeling(QgsRuleBasedLabeling(root))
    contour_layer.setLabelsEnabled(True)
    contour_layer.triggerRepaint()


def style_contour_layer(
    contour_layer,
    index_interval=50.0,
    field_name="ELEV",
    label_mode=LABEL_INDEX,
    main_interval=10.0,
    aux_interval=None,
):
    """Classify contours into index, main and (optionally) auxiliary lines.

    Multiples of ``index_interval`` are index contours, other multiples of
    ``main_interval`` are main contours, and the rest are auxiliary contours.
    Without ``aux_interval`` there are only index and main contours. The
    remainder test tolerates floating-point error.

    Args:
        contour_layer (QgsVectorLayer): Contour line layer.
        index_interval (float): Index contour interval (default 50 m).
        field_name (str): Elevation attribute field name.
        label_mode (str): ``LABEL_NONE`` / ``LABEL_INDEX`` / ``LABEL_MAIN``.
        main_interval (float): Main contour interval (default 10 m).
        aux_interval (float, optional): Auxiliary contour interval, or None for none.
    """
    root_rule = QgsRuleBasedRenderer.Rule(None)

    def add(symbol_colour, width, label, expression=None, otherwise=False):
        symbol = QgsLineSymbol.createSimple(
            {"color": symbol_colour, "width": f"{width:.2f}", "line_style": "solid"}
        )
        rule = QgsRuleBasedRenderer.Rule(symbol)
        rule.setLabel(label)
        if otherwise:
            rule.setIsElse(True)
        else:
            rule.setFilterExpression(expression)
        root_rule.appendChild(rule)

    add(INDEX_COLOUR, INDEX_WIDTH, f"Index contour ({index_interval:g} m)",
        index_expression(field_name, index_interval))
    if aux_interval:
        add(MAIN_COLOUR, MAIN_WIDTH, f"Main contour ({main_interval:g} m)",
            index_expression(field_name, main_interval))
        add(AUX_COLOUR, AUX_WIDTH, f"Auxiliary contour ({aux_interval:g} m)", otherwise=True)
    else:
        add(MAIN_COLOUR, MAIN_WIDTH, f"Main contour ({main_interval:g} m)", otherwise=True)

    contour_layer.setRenderer(QgsRuleBasedRenderer(root_rule))
    apply_contour_labels(
        contour_layer,
        index_interval=index_interval,
        field_name=field_name,
        mode=label_mode,
        main_interval=main_interval,
    )
    contour_layer.triggerRepaint()


def _simplify_contours(path, dem_layer):
    """Thin contour vertices; redrawing a 1 m DEM gets about 15 times faster.

    The line moves by at most half a pixel, and never by more than 1 m.
    """
    tolerance = min(0.5 * dem_layer.rasterUnitsPerPixelX(), 1.0)
    simplified = os.path.splitext(path)[0] + "_simplified.gpkg"
    return processing.run(
        "native:simplifygeometries",
        {"INPUT": path, "METHOD": 0, "TOLERANCE": tolerance, "OUTPUT": simplified},
    )["OUTPUT"]


def generate_contours(
    dem_layer,
    interval=10.0,
    index_interval=50.0,
    output_path=None,
    field_name="ELEV",
    label_mode=LABEL_INDEX,
    aux_interval=None,
):
    """Generate styled contour lines from a DEM into a physical GeoPackage via gdal:contour.

    One ``gdal:contour`` run at the smallest interval; the renderer then sorts the
    lines into index, main and auxiliary contours. Always writes a ``.gpkg`` file
    (never a memory layer) so that several layer instances can share the source.

    Args:
        dem_layer (QgsRasterLayer): Input DEM layer.
        interval (float): Main contour interval (default 10 m).
        index_interval (float): Index contour interval (default 50 m).
        output_path (str, optional): Output ``.gpkg`` path; temporary ``.gpkg`` if omitted.
        field_name (str): Attribute field name for elevation.
        label_mode (str): Elevation label mode.
        aux_interval (float, optional): Auxiliary contour interval, or None for none.

    Returns:
        QgsVectorLayer: Styled contour vector layer.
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

    result = processing.run(
        "gdal:contour",
        {
            "INPUT": with_exact_range(dem_layer.source()),
            "BAND": 1,
            "INTERVAL": base,
            "FIELD_NAME": field_name,
            "CREATE_3D": False,
            "IGNORE_NODATA": False,
            "NODATA": None,
            "OFFSET": 0.0,
            "EXTRA": "",
            "OPTIONS": "",
            "OUTPUT": out_target,
        },
    )
    out = _simplify_contours(result["OUTPUT"], dem_layer)
    layer = QgsVectorLayer(out, f"Contours_{base:g}m", "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Failed to load generated contour layer from {out}")
    layer.setName(f"Contours_{base:g}m")
    style_contour_layer(
        layer,
        index_interval=index_interval,
        field_name=field_name,
        label_mode=label_mode,
        main_interval=interval,
        aux_interval=aux_interval,
    )
    return layer


def generate_hillshade(
    dem_layer,
    azimuth=315.0,
    altitude=45.0,
    opacity=HILLSHADE_OPACITY,
    output_path=None,
):
    """Generate a hillshade raster layer from DEM using gdal:hillshade.

    Args:
        dem_layer (QgsRasterLayer): Input projected DEM layer.
        azimuth (float): Light azimuth in degrees (default 315).
        altitude (float): Light altitude in degrees (default 45).
        opacity (float): Layer opacity in [0, 1] (default 0.18, pale for printing).
        output_path (str, optional): Output GeoTIFF path; temporary if omitted.

    Returns:
        QgsRasterLayer: Styled hillshade raster layer.
    """
    if output_path:
        out_target = output_path
        os.makedirs(os.path.dirname(os.path.abspath(out_target)), exist_ok=True)
    else:
        tmp_dir = tempfile.mkdtemp(prefix="geol_hillshade_")
        out_target = os.path.join(tmp_dir, "hillshade.tif")

    result = processing.run(
        "gdal:hillshade",
        {
            "INPUT": dem_layer.source(),
            "BAND": 1,
            "Z_FACTOR": 1.0,
            "SCALE": 1.0,
            "AZIMUTH": float(azimuth),
            "ALTITUDE": float(altitude),
            "COMPUTE_EDGES": True,
            "ZEVENBERGEN": False,
            "COMBINED": False,
            "MULTIDIRECTIONAL": False,
            "OPTIONS": "",
            "EXTRA": "",
            "OUTPUT": out_target,
        },
    )
    layer = QgsRasterLayer(result["OUTPUT"], "Hillshade")
    if not layer.isValid():
        raise RuntimeError(f"Failed to load hillshade layer from {result['OUTPUT']}")
    if layer.renderer() is not None:
        layer.renderer().setOpacity(float(opacity))
    layer.triggerRepaint()
    return layer










def _overpass_json_to_geojson(overpass_data):
    """Convert Overpass API JSON ways/nodes into a GeoJSON FeatureCollection."""
    nodes = {}
    features = []
    for elem in overpass_data.get("elements", []):
        if elem.get("type") == "node":
            nodes[elem["id"]] = [elem["lon"], elem["lat"]]

    for elem in overpass_data.get("elements", []):
        if elem.get("type") != "way":
            continue
        coords = [nodes[nid] for nid in elem.get("nodes", []) if nid in nodes]
        if len(coords) < 2:
            continue
        tags = elem.get("tags", {})
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "osm_id": elem.get("id"),
                    "highway": tags.get("highway", ""),
                    "name": tags.get("name", ""),
                },
                "geometry": {"type": "LineString", "coordinates": coords},
            }
        )

    return {"type": "FeatureCollection", "features": features}


class OverpassError(RuntimeError):
    """Raised when every Overpass endpoint failed."""


def _bbox_area_km2(bbox):
    """Approximate area (km2) of a WGS84 degree bounding box."""
    mid_lat = (bbox.yMinimum() + bbox.yMaximum()) / 2.0
    width_km = abs(bbox.width()) * 111.32 * math.cos(math.radians(mid_lat))
    height_km = abs(bbox.height()) * 110.57
    return width_km * height_km


def compute_overpass_timeout(area_km2, base=15):
    """Extend the base timeout (s) for larger areas: +0.25 s per km2, at most +45 s."""
    return int(base + min(45.0, max(0.0, area_km2) * 0.25))


def _query_overpass(query, timeout, endpoints=OVERPASS_ENDPOINTS):
    """POST ``query`` to each Overpass endpoint in turn and return the parsed JSON.

    Raises:
        OverpassError: All endpoints failed. The message lists each failure
            (exception class and text) so the cause can be told apart.
    """
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    errors = []
    for endpoint in endpoints:
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={"User-Agent": "GeolRouteMapper-QGIS-Plugin/0.1"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            # A server-side timeout still answers 200, with partial data.
            remark = str(payload.get("remark", ""))
            if "error" in remark.lower():
                raise ValueError(remark)
            return payload
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            log_error(f"Overpass request failed at {endpoint} ({type(exc).__name__})", exc)
            errors.append(f"{type(exc).__name__}: {exc}")
    raise OverpassError(" / ".join(errors))


def _prepare_local_roads(path, dem_layer, work_dir, iface=None):
    """Load a local road file, clip it to the DEM extent and match the DEM CRS.

    Returns:
        QgsVectorLayer | None: Prepared layer (possibly invalid when the file cannot
        be read, so the caller can report it), or None when no road lies inside the DEM.
    """
    layer = QgsVectorLayer(path, "Roads_Local", "ogr")
    if not layer.isValid():
        return layer
    if not layer.crs().isValid():
        layer.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
        notify_user(
            iface,
            "GeolRouteMapper",
            "道路ファイルの座標系が不明なため、EPSG:4326 として扱います。",
            level=Qgis.Warning,
            duration=8,
        )

    dem_crs = dem_layer.crs()
    ext = dem_layer.extent()
    try:
        clipped = processing.run(
            "native:extractbyextent",
            {
                "INPUT": layer,
                "EXTENT": QgsReferencedRectangle(ext, dem_crs),
                "CLIP": False,
                "OUTPUT": os.path.join(work_dir, "roads_local_clipped.gpkg"),
            },
        )["OUTPUT"]
        result = QgsVectorLayer(clipped, "Roads_Local", "ogr")
        if result.isValid() and layer.crs() != dem_crs:
            reprojected = processing.run(
                "native:reprojectlayer",
                {
                    "INPUT": result,
                    "TARGET_CRS": dem_crs,
                    "OUTPUT": os.path.join(work_dir, "roads_local_reprojected.gpkg"),
                },
            )["OUTPUT"]
            result = QgsVectorLayer(reprojected, "Roads_Local", "ogr")
    except Exception as exc:  # processing failures vary by backend
        log_error("Local road clip/reproject failed; using the file as is", exc)
        notify_user(
            iface,
            "GeolRouteMapper",
            "道路ファイルの範囲切り出し・座標変換に失敗したため、元のファイルをそのまま使います。",
            level=Qgis.Warning,
            duration=8,
        )
        return layer

    if result.isValid() and result.featureCount() == 0:
        notify_user(
            iface,
            "GeolRouteMapper",
            "選択した道路ファイルに、DEM の範囲内の道路がありませんでした。道路なしで生成します。",
            level=Qgis.Warning,
            duration=10,
        )
        return None
    return result


def _gsi_substitute(dem_layer, timeout, iface):
    """GSI roads for the DEM extent, or None (with the reason logged)."""
    try:
        layer = fetch_gsi_roads(dem_layer.extent(), dem_layer.crs(), timeout)
    except (OSError, ValueError) as exc:
        log_error("GSI road download failed", exc)
        return None
    notify_user(
        iface,
        "GeolRouteMapper",
        "OpenStreetMap に接続できないため、国土地理院ベクトルタイルの道路を使いました。",
        level=Qgis.Warning,
        duration=10,
    )
    return layer


def fetch_osm_roads(
    dem_layer,
    timeout=15,
    iface=None,
    fallback_file_picker=None,
    output_dir=None,
    gsi_fallback=False,
    prefer_gsi=False,
):
    """Fetch OSM highway vectors within DEM extent via Overpass API, with local fallback.

    Args:
        dem_layer (QgsRasterLayer): Reference DEM layer.
        timeout (int): HTTP request timeout in seconds (default 15).
        iface: Optional QgisInterface for messageBar alerts.
        fallback_file_picker (callable, optional): Callback returning a local GeoJSON/GML path.
        output_dir (str, optional): Directory to save temporary road GeoJSON.
        gsi_fallback (bool): If Overpass fails, use GSI vector tiles (Japan only)
            before asking for a local file.
        prefer_gsi (bool): Try GSI first, then OSM (and the local file).

    Returns:
        QgsVectorLayer | None: Road vector layer, or None if cancelled.
    """
    if prefer_gsi:
        try:
            return _style_roads(
                fetch_gsi_roads(dem_layer.extent(), dem_layer.crs(), timeout)
            )
        except (OSError, ValueError) as exc:
            log_error("GSI road download failed; trying OSM", exc)
            gsi_fallback = False

    work_dir = output_dir or tempfile.mkdtemp(prefix="geol_roads_")
    os.makedirs(work_dir, exist_ok=True)
    road_geojson_path = os.path.join(work_dir, "osm_roads.geojson")

    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    xform = QgsCoordinateTransform(dem_layer.crs(), wgs84, QgsProject.instance())
    bbox = xform.transformBoundingBox(dem_layer.extent())

    area_km2 = _bbox_area_km2(bbox)
    if area_km2 > MAX_RECOMMENDED_AREA_KM2:
        notify_user(
            iface,
            "GeolRouteMapper",
            f"DEM の範囲が約 {area_km2:.0f} km² と広く、OSM 道路の取得に時間がかかるか失敗する可能性があります。",
            level=Qgis.Warning,
            duration=8,
        )
    effective_timeout = compute_overpass_timeout(area_km2, timeout)

    query = (
        f"[out:json][timeout:{effective_timeout}];"
        f'(way["highway"]({bbox.yMinimum():.6f},{bbox.xMinimum():.6f},'
        f"{bbox.yMaximum():.6f},{bbox.xMaximum():.6f}););"
        "out body;>;out skel qt;"
    )

    road_layer = None
    try:
        log_info(
            f"Querying Overpass API for roads in bbox {bbox.toString(4)} "
            f"(area {area_km2:.1f} km2, timeout {effective_timeout} s)"
        )
        payload = _query_overpass(query, effective_timeout)
        geojson = _overpass_json_to_geojson(payload)
        with open(road_geojson_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(geojson, f, ensure_ascii=False)
        road_layer = QgsVectorLayer(road_geojson_path, "Roads_OSM", "ogr")
    except (OverpassError, ValueError, KeyError) as exc:
        log_error("Overpass API request failed", exc)
        road_layer = _gsi_substitute(dem_layer, effective_timeout, iface) if gsi_fallback else None
        if road_layer is None:
            notify_user(
                iface,
                "GeolRouteMapper",
                f"Overpass API取得に失敗しました（{exc}）。ローカルの道路ベクタファイル"
                f"（{LOCAL_ROAD_FORMATS_TEXT}）を選択してください。",
                level=Qgis.Warning,
                duration=10,
            )
            local_path = fallback_file_picker() if fallback_file_picker is not None else ""
            if local_path:
                road_layer = _prepare_local_roads(local_path, dem_layer, work_dir, iface)
            else:
                notify_user(
                    iface,
                    "GeolRouteMapper",
                    "道路ファイルが選択されなかったため、道路なしでベースマップを生成します。",
                    level=Qgis.Info,
                    duration=6,
                )
                return None

    if road_layer is None:
        return None

    if not road_layer.isValid():
        log_error("Loaded road vector layer is invalid.")
        notify_user(
            iface,
            "GeolRouteMapper",
            "道路レイヤを読み込めませんでした。道路なしで生成します。ファイルの形式と内容を確認してください。",
            level=Qgis.Critical,
            duration=10,
        )
        return None

    return _style_roads(road_layer)


def _style_roads(road_layer):
    """White-cored casing line: it stays distinct from contours in black and white."""
    from qgis.core import QgsSimpleLineSymbolLayer

    casing_colour = QColor(ROAD_CASING_COLOUR)
    casing_colour.setAlphaF(ROAD_CASING_OPACITY)
    casing = QgsSimpleLineSymbolLayer(casing_colour, ROAD_CASING_WIDTH)
    core = QgsSimpleLineSymbolLayer(QColor(ROAD_CORE_COLOUR), ROAD_CORE_WIDTH)
    for layer in (casing, core):
        layer.setPenCapStyle(Qt.RoundCap)
        layer.setPenJoinStyle(Qt.RoundJoin)
    symbol = QgsLineSymbol()
    symbol.deleteSymbolLayer(0)
    symbol.appendSymbolLayer(casing)  # drawn first, so it is the outline
    symbol.appendSymbolLayer(core)
    road_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    road_layer.setOpacity(1.0)
    road_layer.triggerRepaint()
    return road_layer


def create_basemap_groups(
    contour_layer,
    road_layer=None,
    hillshade_layer=None,
    project=None,
):
    """Register the layers in one 'Basemap' group, each of them once.

    Top to bottom: roads, contours, hillshade. A previous basemap
    (including the older two-group layout) is replaced.

    Returns:
        QgsLayerTreeGroup: The created group.
    """
    proj = project or QgsProject.instance()
    root = proj.layerTreeRoot()
    for name in (BASEMAP_GROUP_NAME,) + LEGACY_BASEMAP_GROUP_NAMES:
        existing = root.findGroup(name)
        if existing is not None:
            root.removeChildNode(existing)

    group = root.addGroup(BASEMAP_GROUP_NAME)
    if road_layer is not None:
        set_credit(road_layer)
    for layer in (road_layer, contour_layer, hillshade_layer):
        if layer is not None and layer.isValid():
            proj.addMapLayer(layer, False)
            group.addLayer(layer)
    return group


@dataclass
class BasemapOptions:
    """What the basemap contains. Everything else uses the default style."""

    index_interval: float = 50.0
    contour_interval: float = 10.0  # main contours
    aux_interval: float = 1.0
    aux_enabled: bool = True
    label_mode: str = LABEL_INDEX
    hillshade: bool = False
    fetch_roads: bool = True
    prefer_gsi: bool = True


@dataclass
class BasemapResult:
    roads_missing: bool = False
    timing: str = ""


def generate_basemap(proj_dem, options, folder, iface=None, road_picker=None):
    """Make the basemap layers for a metre-based DEM and register the ``Basemap`` group.

    ``road_picker`` returns a local road file path ("" when the user cancels, which
    only skips the roads).
    """
    clock = StepClock()
    os.makedirs(folder, exist_ok=True)
    contours = generate_contours(
        proj_dem,
        interval=options.contour_interval,
        index_interval=options.index_interval,
        label_mode=options.label_mode,
        aux_interval=options.aux_interval if options.aux_enabled else None,
    )
    clock.lap("等高線")
    hillshade = (
        generate_hillshade(proj_dem, output_path=unused_path(folder, "hillshade", ".tif"))
        if options.hillshade
        else None
    )
    clock.lap("陰影起伏")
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
    saved = {
        layer.name(): layer for layer in persist_layers([contours, roads], folder, "basemap")
    }
    contours, roads = (
        None if layer is None else saved.get(layer.name()) for layer in (contours, roads)
    )
    create_basemap_groups(contours, road_layer=roads, hillshade_layer=hillshade)
    clock.lap("保存と表示")
    log_info(f"Basemap timing: {clock.text()}")
    return BasemapResult(
        roads_missing=options.fetch_roads and roads is None,
        timing=clock.text(),
    )
