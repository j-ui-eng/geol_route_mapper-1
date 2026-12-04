# -*- coding: utf-8 -*-
"""Roads from the GSI (Geospatial Information Authority of Japan) vector tiles.

Used when OpenStreetMap's Overpass servers are unavailable. The tile set is
published as experimental; credit "国土地理院ベクトルタイル" when sharing maps.
"""

import math
import os
import tempfile
import urllib.error
import urllib.request

from osgeo import gdal
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsVectorLayer,
)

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
    layer = QgsVectorLayer(
        f"MultiLineString?crs={crs.authid()}&field=ft_code:integer", "Roads_GSI", "memory"
    )
    features = []
    folder = tempfile.mkdtemp(prefix="geol_gsi_")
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
    if not features:
        raise ValueError("範囲内の道路が見つかりません。")
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer
