# -*- coding: utf-8 -*-
"""Input for ``gdal:contour`` that cannot be limited by stored statistics.

GDAL takes the stored minimum and maximum of a raster as the range of contour
levels. Approximate statistics (for example in a ``.aux.xml`` written by QGIS)
then drop every contour outside them without any message.
"""

import os
import tempfile

from osgeo import gdal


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
