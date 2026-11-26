# -*- coding: utf-8 -*-
"""Basemap generation from DEM: contours, hillshade, GRASS streams, and OSM/local roads."""

import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import processing
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsLineSymbol,
    QgsProject,
    QgsRasterLayer,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)

from .utils import log_error, log_info, notify_user, resolve_algorithm_id

OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"


def style_contour_layer(contour_layer, index_interval=50.0, field_name="ELEV"):
    """Apply QgsRuleBasedRenderer to distinguish index and intermediate contours.

    Args:
        contour_layer (QgsVectorLayer): Contour line layer.
        index_interval (float): Interval for thick index contours (default 50 m).
        field_name (str): Elevation attribute field name.
    """
    root_rule = QgsRuleBasedRenderer.Rule(None)

    index_sym = QgsLineSymbol.createSimple(
        {"color": "#5C4033", "width": "0.55", "line_style": "solid"}
    )
    index_rule = QgsRuleBasedRenderer.Rule(index_sym)
    index_rule.setLabel(f"計曲線 ({int(index_interval)}m)")
    index_rule.setFilterExpression(f'"{field_name}" % {int(index_interval)} = 0')
    root_rule.appendChild(index_rule)

    inter_sym = QgsLineSymbol.createSimple(
        {"color": "#8B7355", "width": "0.22", "line_style": "solid"}
    )
    inter_rule = QgsRuleBasedRenderer.Rule(inter_sym)
    inter_rule.setLabel("主曲線")
    inter_rule.setIsElse(True)
    root_rule.appendChild(inter_rule)

    contour_layer.setRenderer(QgsRuleBasedRenderer(root_rule))
    contour_layer.triggerRepaint()


def generate_contours(
    dem_layer,
    interval=10.0,
    index_interval=50.0,
    output_path=None,
    field_name="ELEV",
):
    """Generate styled contour lines from a DEM into a physical GeoPackage via gdal:contour.

    Always writes to a physical ``.gpkg`` file (never a memory layer) so that
    multiple layer instances can safely reference the same geometry source.

    Args:
        dem_layer (QgsRasterLayer): Input DEM layer.
        interval (float): Contour interval in DEM vertical units (default 10 m).
        index_interval (float): Index contour interval (default 50 m).
        output_path (str, optional): Output ``.gpkg`` path; temporary ``.gpkg`` if omitted.
        field_name (str): Attribute field name for elevation.

    Returns:
        QgsVectorLayer: Styled contour vector layer.
    """
    if output_path:
        out_target = output_path
        os.makedirs(os.path.dirname(os.path.abspath(out_target)), exist_ok=True)
    else:
        tmp_dir = tempfile.mkdtemp(prefix="geol_contours_")
        out_target = os.path.join(tmp_dir, f"contours_{int(interval)}m.gpkg")

    result = processing.run(
        "gdal:contour",
        {
            "INPUT": dem_layer.source(),
            "BAND": 1,
            "INTERVAL": float(interval),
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
    out = result["OUTPUT"]
    layer = QgsVectorLayer(out, f"等高線_{int(interval)}m", "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Failed to load generated contour layer from {out}")
    layer.setName(f"等高線_{int(interval)}m")
    style_contour_layer(layer, index_interval=index_interval, field_name=field_name)
    return layer


def generate_hillshade(
    dem_layer,
    azimuth=315.0,
    altitude=45.0,
    opacity=0.40,
    output_path=None,
):
    """Generate a hillshade raster layer from DEM using gdal:hillshade.

    Args:
        dem_layer (QgsRasterLayer): Input projected DEM layer.
        azimuth (float): Light azimuth in degrees (default 315).
        altitude (float): Light altitude in degrees (default 45).
        opacity (float): Layer opacity in [0, 1] (default 0.40).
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
    layer = QgsRasterLayer(result["OUTPUT"], "陰影起伏")
    if not layer.isValid():
        raise RuntimeError(f"Failed to load hillshade layer from {result['OUTPUT']}")
    if layer.renderer() is not None:
        layer.renderer().setOpacity(float(opacity))
    layer.triggerRepaint()
    return layer


def _dem_cache_key(dem_source):
    """Compute a deterministic cache key from DEM path and modification time."""
    norm = os.path.abspath(dem_source) if os.path.exists(dem_source) else str(dem_source)
    mtime = os.path.getmtime(dem_source) if os.path.exists(dem_source) else 0.0
    raw = f"{norm}|{mtime}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def extract_streams(dem_layer, threshold=500, output_dir=None, use_cache=True):
    """Extract stream network from DEM via r.fill.dir -> r.watershed -> r.to.vect.

    Caches the sink-filled DEM (``dem_filled_<hash>.tif``) keyed by DEM path and
    mtime so repeated runs with different thresholds skip ``r.fill.dir``.

    Args:
        dem_layer (QgsRasterLayer): Input projected DEM layer.
        threshold (int): Minimum watershed accumulation threshold in cells.
        output_dir (str, optional): Directory for intermediate/output files.
        use_cache (bool): Reuse cached filled DEM if available (default True).

    Returns:
        QgsVectorLayer: Styled stream LineString vector layer.
    """
    work_dir = output_dir or tempfile.mkdtemp(prefix="geol_streams_")
    os.makedirs(work_dir, exist_ok=True)

    cache_dir = output_dir or os.path.join(
        tempfile.gettempdir(), "geol_route_mapper_cache"
    )
    os.makedirs(cache_dir, exist_ok=True)
    cache_key = _dem_cache_key(dem_layer.source())

    alg_fill = resolve_algorithm_id(["grass7:r.fill.dir", "grass:r.fill.dir"])
    alg_ws = resolve_algorithm_id(["grass7:r.watershed", "grass:r.watershed"])
    alg_tovect = resolve_algorithm_id(["grass7:r.to.vect", "grass:r.to.vect"])

    filled_path = os.path.join(cache_dir, f"dem_filled_{cache_key}.tif")
    dir_path = os.path.join(cache_dir, f"flow_dir_{cache_key}.tif")
    areas_path = os.path.join(cache_dir, f"problem_areas_{cache_key}.tif")
    stream_raster_path = os.path.join(work_dir, "streams.tif")
    stream_vect_path = os.path.join(work_dir, "streams.gpkg")

    if use_cache and os.path.exists(filled_path) and os.path.getsize(filled_path) > 0:
        log_info(f"Reusing cached sink-filled DEM: {filled_path}")
        filled_dem_src = filled_path
    else:
        fill_res = processing.run(
            alg_fill,
            {
                "input": dem_layer.source(),
                "format": 0,
                "output": filled_path,
                "direction": dir_path,
                "areas": areas_path,
            },
        )
        filled_dem_src = fill_res["output"]

    ws_res = processing.run(
        alg_ws,
        {
            "elevation": filled_dem_src,
            "threshold": int(threshold),
            "stream": stream_raster_path,
        },
    )

    vect_res = processing.run(
        alg_tovect,
        {
            "input": ws_res["stream"],
            "type": 0,  # line
            "column": "value",
            "-s": True,
            "output": stream_vect_path,
        },
    )

    layer = QgsVectorLayer(vect_res["output"], "沢・水系", "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Failed to load stream vector layer from {vect_res['output']}")

    stream_sym = QgsLineSymbol.createSimple(
        {"color": "#1E88E5", "width": "0.45", "line_style": "solid"}
    )
    layer.setRenderer(QgsSingleSymbolRenderer(stream_sym))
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


def fetch_osm_roads(
    dem_layer,
    timeout=15,
    iface=None,
    fallback_file_picker=None,
    output_dir=None,
):
    """Fetch OSM highway vectors within DEM extent via Overpass API, with local fallback.

    Args:
        dem_layer (QgsRasterLayer): Reference DEM layer.
        timeout (int): HTTP request timeout in seconds (default 15).
        iface: Optional QgisInterface for messageBar alerts.
        fallback_file_picker (callable, optional): Callback returning a local GeoJSON/GML path.
        output_dir (str, optional): Directory to save temporary road GeoJSON.

    Returns:
        QgsVectorLayer | None: Road vector layer, or None if cancelled.
    """
    work_dir = output_dir or tempfile.mkdtemp(prefix="geol_roads_")
    os.makedirs(work_dir, exist_ok=True)
    road_geojson_path = os.path.join(work_dir, "osm_roads.geojson")

    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    xform = QgsCoordinateTransform(dem_layer.crs(), wgs84, QgsProject.instance())
    bbox = xform.transformBoundingBox(dem_layer.extent())

    query = (
        f"[out:json][timeout:{int(timeout)}];"
        f'(way["highway"]({bbox.yMinimum():.6f},{bbox.xMinimum():.6f},'
        f"{bbox.yMaximum():.6f},{bbox.xMaximum():.6f}););"
        "out body;>;out skel qt;"
    )
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(
        OVERPASS_ENDPOINT,
        data=data,
        headers={"User-Agent": "GeolRouteMapper-QGIS-Plugin/0.1"},
    )

    road_layer = None
    try:
        log_info(f"Querying Overpass API for roads in bbox {bbox.toString(4)}")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        geojson = _overpass_json_to_geojson(payload)
        with open(road_geojson_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(geojson, f, ensure_ascii=False)
        road_layer = QgsVectorLayer(road_geojson_path, "道路_OSM", "ogr")
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        TimeoutError,
        OSError,
        ValueError,
    ) as exc:
        log_error("Overpass API request failed; switching to local file fallback", exc)
        notify_user(
            iface,
            "GeolRouteMapper",
            f"Overpass API取得に失敗しました（{exc}）。ローカルの道路ベクタファイル（GeoJSON/GML）を選択してください。",
            level=Qgis.Warning,
            duration=10,
        )
        if fallback_file_picker is not None:
            local_path = fallback_file_picker()
            if local_path:
                road_layer = QgsVectorLayer(local_path, "道路_ローカル", "ogr")

    if road_layer is not None and road_layer.isValid():
        road_sym = QgsLineSymbol.createSimple(
            {"color": "#D95F02", "width": "0.50", "line_style": "solid"}
        )
        road_layer.setRenderer(QgsSingleSymbolRenderer(road_sym))
        road_layer.triggerRepaint()
        return road_layer

    if road_layer is not None and not road_layer.isValid():
        log_error("Loaded road vector layer is invalid.")
    return None


def create_basemap_groups(
    contour_layer,
    stream_layer=None,
    road_layer=None,
    hillshade_layer=None,
    index_interval=50.0,
    field_name="ELEV",
    project=None,
):
    """Register 'ベースマップ_等高線のみ' and 'ベースマップ_沢・道入り' groups.

    Creates a separate ``QgsVectorLayer`` instance from ``contour_layer.source()``
    for the second group (avoiding ``clone()`` on memory layers) and re-applies
    the contour renderer style.

    Args:
        contour_layer (QgsVectorLayer): Styled contour layer (file-backed).
        stream_layer (QgsVectorLayer, optional): Styled stream layer.
        road_layer (QgsVectorLayer, optional): Styled road layer.
        hillshade_layer (QgsRasterLayer, optional): Hillshade raster (placed at bottom).
        index_interval (float): Index contour interval for re-styling.
        field_name (str): Elevation field name for re-styling.
        project (QgsProject, optional): Target QGIS project (defaults to instance()).

    Returns:
        tuple[QgsLayerTreeGroup, QgsLayerTreeGroup]: The two created layer groups.
    """
    proj = project or QgsProject.instance()
    root = proj.layerTreeRoot()

    group_names = ("ベースマップ_等高線のみ", "ベースマップ_沢・道入り")
    for name in group_names:
        existing = root.findGroup(name)
        if existing is not None:
            root.removeChildNode(existing)

    # Group 1: Contours only
    grp_contour = root.addGroup(group_names[0])
    proj.addMapLayer(contour_layer, False)
    grp_contour.addLayer(contour_layer)

    # Group 2: Roads + Streams + Contours + Hillshade (bottom)
    grp_full = root.addGroup(group_names[1])
    if contour_layer.providerType() == "ogr":
        contour_copy = QgsVectorLayer(
            contour_layer.source(), contour_layer.name(), "ogr"
        )
    else:
        contour_copy = contour_layer.clone()
        contour_copy.setName(contour_layer.name())
    style_contour_layer(
        contour_copy, index_interval=index_interval, field_name=field_name
    )

    if road_layer is not None and road_layer.isValid():
        proj.addMapLayer(road_layer, False)
        grp_full.addLayer(road_layer)
    if stream_layer is not None and stream_layer.isValid():
        proj.addMapLayer(stream_layer, False)
        grp_full.addLayer(stream_layer)

    proj.addMapLayer(contour_copy, False)
    grp_full.addLayer(contour_copy)

    if hillshade_layer is not None and hillshade_layer.isValid():
        proj.addMapLayer(hillshade_layer, False)
        grp_full.addLayer(hillshade_layer)

    return grp_contour, grp_full
