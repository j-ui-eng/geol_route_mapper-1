# -*- coding: utf-8 -*-
"""Roads for the basemap: GSI vector tiles, OSM (Overpass) or a local file, plus source credits.

OSM credit: https://www.openstreetmap.org/copyright (ODbL).
GSI: https://github.com/gsi-cyberjapan/gsimaps-vector-experiment (the tile set is
experimental; credit "国土地理院ベクトルタイル" when sharing maps).
"""

import json
import math
import os
import shutil
import sqlite3
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing

import processing
from osgeo import gdal
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsLineSymbol,
    QgsProject,
    QgsReferencedRectangle,
    QgsSimpleLineSymbolLayer,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

from .utils import log_error, log_info, notify_user

# One thin line: it stays quiet under hand-written notes in a black-and-white print.
ROAD_COLOUR, ROAD_WIDTH, ROAD_OPACITY = "#555555", 0.35, 0.9

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
OVERPASS_ENDPOINT = OVERPASS_ENDPOINTS[0]
MAX_RECOMMENDED_AREA_KM2 = 200.0

LOCAL_ROAD_FILE_FILTER = (
    "Vector Files (*.geojson *.json *.gml *.gpkg *.shp *.fgb);;All Files (*)"
)
LOCAL_ROAD_FORMATS_TEXT = "GeoJSON / GML / GeoPackage / Shapefile / FlatGeobuf"


# -- GSI vector tiles ---------------------------------------------------



TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap/{z}/{x}/{y}.pbf"
ZOOM = 16
MAX_TILES = 600
JAPAN = (122.0, 20.0, 154.0, 46.0)  # lon/lat bounds


def tile_range(west, south, east, north, zoom=ZOOM):
    """``(x, y)`` of every tile touching the lon/lat box."""
    count = 2 ** zoom

    def column(lon):
        return int((lon + 180.0) / 360.0 * count)

    def row(lat):
        return int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * count)

    return [
        (x, y)
        for x in range(column(west), column(east) + 1)
        for y in range(row(north), row(south) + 1)
    ]


def _download(url, timeout):
    """Tile bytes, or None where there is no tile (sea, outside coverage)."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "GeolRouteMapper-QGIS-Plugin/0.1"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def fetch_gsi_roads(extent, crs, timeout=15, download=_download):
    """Road lines inside ``extent`` as a memory layer in ``crs``.

    Raises:
        ValueError: Outside Japan, too large, or no road found.
        OSError: A tile could not be downloaded.
    """
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    box = QgsCoordinateTransform(crs, wgs84, QgsProject.instance()).transformBoundingBox(extent)
    if not (
        JAPAN[0] <= box.xMinimum() and box.xMaximum() <= JAPAN[2]
        and JAPAN[1] <= box.yMinimum() and box.yMaximum() <= JAPAN[3]
    ):
        raise ValueError("国土地理院の道路データは日本国内だけです。")
    tiles = tile_range(box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum())
    if len(tiles) > MAX_TILES:
        raise ValueError("範囲が広すぎます。生成する範囲を狭くしてください。")

    to_target = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem("EPSG:3857"), crs, QgsProject.instance()
    )
    clip = QgsGeometry.fromRect(extent)
    layer = QgsVectorLayer("MultiLineString?field=ft_code:integer", "Roads_GSI", "memory")
    layer.setCrs(crs)
    features = []
    folder = tempfile.mkdtemp(prefix="geol_gsi_")
    try:
        for x, y in tiles:
            data = download(TILE_URL.format(z=ZOOM, x=x, y=y), timeout)
            if not data:
                continue
            path = os.path.join(folder, f"{x}_{y}.pbf")
            with open(path, "wb") as handle:
                handle.write(data)
            dataset = gdal.OpenEx(path, open_options=[f"X={x}", f"Y={y}", f"Z={ZOOM}"])
            road = None if dataset is None else dataset.GetLayerByName("road")
            if road is None:
                continue
            for item in road:
                geometry = QgsGeometry.fromWkt(item.GetGeometryRef().ExportToWkt())
                geometry.transform(to_target)
                geometry = geometry.intersection(clip)
                if geometry.isEmpty():
                    continue
                geometry.convertToMultiType()
                feature = QgsFeature(layer.fields())
                feature.setGeometry(geometry)
                feature.setAttributes([item.items().get("ftCode")])
                features.append(feature)
    finally:  # the tiles are only read here; the road lines are in memory
        dataset = road = item = None
        shutil.rmtree(folder, ignore_errors=True)
    if not features:
        raise ValueError("範囲内の道路が見つかりません。")
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


# -- source credits ------------------------------------------------------


CREDITS = {
    "Roads_OSM": "© OpenStreetMap contributors (ODbL) https://www.openstreetmap.org/copyright",
    "Roads_GSI": "国土地理院ベクトルタイル提供実験 "
    "https://github.com/gsi-cyberjapan/gsimaps-vector-experiment",
}


def set_credit(layer):
    """Record the credit in the layer metadata; other layers are left alone."""
    credit = CREDITS.get(layer.name())
    if credit:
        metadata = layer.metadata()
        metadata.setRights([credit])
        layer.setMetadata(metadata)


def is_road_layer(layer):
    """True for the road layers of the Basemap (``Roads_GSI``, ``Roads_OSM``, ``Roads_Local``)."""
    return layer.name().startswith("Roads_")


def credit_of(layer):
    """The recorded credit, or an empty string."""
    return "; ".join(layer.metadata().rights())


def credits_of(layers):
    """Distinct credits of ``layers`` in order."""
    return list(dict.fromkeys(filter(None, (credit_of(layer) for layer in layers))))


def write_mbtiles_attribution(path, credits):
    """Store the credits under the ``attribution`` key of an MBTiles file."""
    if not credits:
        return
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("DELETE FROM metadata WHERE name = 'attribution'")
        database.execute(
            "INSERT INTO metadata (name, value) VALUES ('attribution', ?)",
            ("; ".join(credits),),
        )


# -- OSM / local file ----------------------------------------------------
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
            return style_roads(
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

    return style_roads(road_layer)


def style_roads(road_layer):
    """Thin single grey line (replaces the older white-cased double line)."""
    colour = QColor(ROAD_COLOUR)
    colour.setAlphaF(ROAD_OPACITY)
    line = QgsSimpleLineSymbolLayer(colour, ROAD_WIDTH)
    line.setPenCapStyle(Qt.RoundCap)
    line.setPenJoinStyle(Qt.RoundJoin)
    symbol = QgsLineSymbol()
    symbol.deleteSymbolLayer(0)
    symbol.appendSymbolLayer(line)
    road_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    road_layer.setOpacity(1.0)
    road_layer.triggerRepaint()
    return road_layer
