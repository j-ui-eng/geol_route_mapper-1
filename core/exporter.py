# -*- coding: utf-8 -*-
"""Export geological vectors to EPSG:4326 GeoJSON and basemap/boundaries to MBTiles."""

import os
import tempfile

import processing
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
)

from .utils import log_error, log_info, resolve_algorithm_id


def _sanitize_filename(name):
    """Sanitize a layer name into a safe filename."""
    invalid = '<>:"/\\|?*'
    cleaned = "".join("_" if c in invalid else c for c in name).strip()
    return cleaned or "layer"


def export_layers_to_geojson(layers, output_dir, project=None):
    """Batch-export vector layers to EPSG:4326 UTF-8 GeoJSON using writeAsVectorFormatV3.

    Args:
        layers (list[QgsVectorLayer]): Vector layers to export.
        output_dir (str): Destination directory.
        project (QgsProject, optional): Project providing transform context.

    Returns:
        list[str]: Paths of exported GeoJSON files.
    """
    os.makedirs(output_dir, exist_ok=True)
    proj = project or QgsProject.instance()
    target_crs = QgsCoordinateReferenceSystem("EPSG:4326")
    exported_paths = []

    for layer in layers:
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
            continue

        out_path = os.path.join(output_dir, f"{_sanitize_filename(layer.name())}.geojson")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GeoJSON"
        options.fileEncoding = "UTF-8"
        options.ct = QgsCoordinateTransform(
            layer.crs(), target_crs, proj.transformContext()
        )

        err, err_msg, new_filename, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer,
            out_path,
            proj.transformContext(),
            options,
        )
        if err != QgsVectorFileWriter.NoError:
            log_error(f"GeoJSON export failed for {layer.name()}: {err_msg}")
            raise RuntimeError(f"Failed to export {layer.name()}: {err_msg}")

        final_path = new_filename or out_path
        exported_paths.append(final_path)
        log_info(f"Exported GeoJSON (EPSG:4326): {final_path}")

    return exported_paths


def export_to_mbtiles(
    output_mbtiles,
    extent,
    crs,
    min_zoom=12,
    max_zoom=17,
    dpi=96,
):
    """Package visible map layers into a single offline MBTiles file.

    Generates XYZ tiles via ``qgis:tilesxyzdirectory`` (or ``native:tilesxyzdirectory``)
    and converts them to MBTiles via ``gdal:translate`` (with GDAL_WMS XML descriptor).

    Args:
        output_mbtiles (str): Destination .mbtiles file path.
        extent (QgsRectangle): Export spatial extent.
        crs (QgsCoordinateReferenceSystem): CRS of ``extent``.
        min_zoom (int): Minimum zoom level (default 12).
        max_zoom (int): Maximum zoom level (default 17).
        dpi (int): Tile rendering DPI (default 96).

    Returns:
        str: Path to the generated MBTiles file.
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_mbtiles)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="geol_xyz_")
    xyz_dir = os.path.join(tmp_dir, "tiles")
    os.makedirs(xyz_dir, exist_ok=True)

    alg_xyz = resolve_algorithm_id(
        ["qgis:tilesxyzdirectory", "native:tilesxyzdirectory"]
    )
    extent_str = (
        f"{extent.xMinimum()},{extent.xMaximum()},"
        f"{extent.yMinimum()},{extent.yMaximum()} [{crs.authid()}]"
    )

    processing.run(
        alg_xyz,
        {
            "EXTENT": extent_str,
            "ZOOM_MIN": int(min_zoom),
            "ZOOM_MAX": int(max_zoom),
            "DPI": int(dpi),
            "TILE_FORMAT": 0,  # PNG
            "QUALITY": 75,
            "METATILESIZE": 4,
            "TILE_WIDTH": 256,
            "TILE_HEIGHT": 256,
            "TMS_CONVENTION": False,
            "OUTPUT_DIRECTORY": xyz_dir,
        },
    )

    # Build a local GDAL_WMS XML pointing to the generated XYZ directory for gdal:translate
    xyz_url_base = xyz_dir.replace("\\", "/")
    wms_xml_path = os.path.join(tmp_dir, "local_xyz.xml")
    wms_xml = f"""<GDAL_WMS>
  <Service name="TMS">
    <ServerUrl>file:///{xyz_url_base}/${{z}}/${{x}}/${{y}}.png</ServerUrl>
  </Service>
  <DataWindow>
    <UpperLeftX>-20037508.34</UpperLeftX>
    <UpperLeftY>20037508.34</UpperLeftY>
    <LowerRightX>20037508.34</LowerRightX>
    <LowerRightY>-20037508.34</LowerRightY>
    <TileLevel>{int(max_zoom)}</TileLevel>
    <TileCountX>1</TileCountX>
    <TileCountY>1</TileCountY>
    <YOrigin>top</YOrigin>
  </DataWindow>
  <Projection>EPSG:3857</Projection>
  <BlockSizeX>256</BlockSizeX>
  <BlockSizeY>256</BlockSizeY>
  <BandsCount>4</BandsCount>
</GDAL_WMS>
"""
    with open(wms_xml_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(wms_xml)

    processing.run(
        "gdal:translate",
        {
            "INPUT": wms_xml_path,
            "TARGET_CRS": None,
            "NODATA": None,
            "COPY_SUBDATASETS": False,
            "OPTIONS": "",
            "EXTRA": "-of MBTILES",
            "DATA_TYPE": 0,
            "OUTPUT": output_mbtiles,
        },
    )

    log_info(f"Exported MBTiles (Z{min_zoom}-Z{max_zoom}): {output_mbtiles}")
    return output_mbtiles
