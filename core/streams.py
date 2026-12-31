# -*- coding: utf-8 -*-
"""Stream lines from a DEM, with NumPy, GDAL/OGR and the standard library only.

Steps:

1. D8 flow: each cell drains to its steepest lower neighbour (NoData is never
   entered). A cell with no lower neighbour is a pit.
2. Pits are routed out, not filled cell by cell: every cell gets the label of
   the pit it drains to (pointer jumping), the basins are joined by their lowest
   pass, and a priority flood over the basins (``heapq``, one entry per basin
   pair) finds where each basin spills. A cell on the edge of the grid or next
   to NoData can always spill out. The path from the spill cell down to the
   pit is then reversed, so the water crosses the pit to the spill point. Flat
   cells are one-cell basins, flooded in order from the outlet, so a flat
   drains towards its outlet.
3. Flow accumulation in topological order (cells whose donors are all done,
   one vectorised step at a time).
4. Stream cells: catchment area at least the threshold, on terrain at least
   ``min_slope`` degrees steep (the raw DEM, as ``numpy.gradient``), so a
   plain gets no stream lines. On a 1 m DEM the floor of a mountain stream is
   often locally flat, so along each stream a flat gap shorter than
   ``MIN_RUN_M`` between steep parts is kept, and then a steep piece shorter
   than that is dropped: one flat cell does not cut a stream, and no crumbs
   are left on a plain.
5. Lines from each head and each confluence down to the next confluence or the
   end, thinned by one cell (Douglas-Peucker) and written with OGR.
"""

import heapq
import math
import os

import numpy as np
from osgeo import gdal, ogr, osr

STREAM_THRESHOLD_HA = 5.0  # catchment area of the smallest stream (1 ha = 10,000 m2)
STREAM_MIN_SLOPE = 2.0  # degrees; flatter cells get no stream
MIN_RUN_M = 20.0  # flat gaps and lone pieces shorter than this along a stream are evened out
AREA_FIELD = "AREA_HA"

# Memory. Measured before the routing was made lighter: 25 million cells peaked at about
# 5.44 GB, 5.44e9 / 25e6 = about 218 bytes per cell. The lighter routing peaks at about
# 40 % of the old one on the same DEMs (tracemalloc: 196-211 -> 71-83 bytes per cell),
# so 218 x 0.4 = about 87, rounded up to 100 bytes per cell. A DEM full of pits (white
# noise) needs about 128 bytes per cell, so the worst case is taken as 130.
BYTES_PER_CELL = 100
BYTES_PER_CELL_MAX = 130
MAX_STREAM_CELLS = 20_000_000  # about 2-3 GB; more asks first (panel) or is refused (API)


def estimated_memory_gb(cells):
    """Rough peak memory (GB) of a stream run over ``cells`` DEM cells, for a usual DEM."""
    return cells * BYTES_PER_CELL / 1e9


def estimated_memory_gb_max(cells):
    """Peak memory (GB) of a stream run over ``cells`` DEM cells when the DEM is full of pits."""
    return cells * BYTES_PER_CELL_MAX / 1e9


def memory_range_text(cells):
    """The memory estimate as a range, usual to many pits, e.g. ``約 2.0〜2.6 GB``."""
    return f"約 {estimated_memory_gb(cells):.1f}〜{estimated_memory_gb_max(cells):.1f} GB"


class StreamSizeError(ValueError):
    """The DEM has more cells than ``MAX_STREAM_CELLS`` for a stream run."""

    def __init__(self, cells, limit):
        super().__init__(
            f"沢を抽出するには DEM が大きすぎます（{cells:,} セル、上限 {limit:,} セル。"
            f"必要なメモリの目安は{memory_range_text(cells)}）。"
            "範囲を狭めるか、解像度の粗い DEM を使ってください。"
        )
        self.cells = cells
        self.limit = limit


def check_stream_size(cells):
    """Raise ``StreamSizeError`` when ``cells`` is over ``MAX_STREAM_CELLS``."""
    if cells > MAX_STREAM_CELLS:
        raise StreamSizeError(cells, MAX_STREAM_CELLS)


# Row and column steps of the eight neighbours.
_STEPS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def _shifted(array, dy, dx, fill):
    """``array`` moved so that cell (r, c) holds the value of (r + dy, c + dx)."""
    rows, cols = array.shape
    out = np.full(array.shape, fill, dtype=array.dtype)
    out[max(0, -dy):rows - max(0, dy), max(0, -dx):cols - max(0, dx)] = array[
        max(0, dy):rows - max(0, -dy), max(0, dx):cols - max(0, -dx)
    ]
    return out


def _steepest_receivers(z, valid, dx, dy):
    """D8 receivers (flat indices; a pit or NoData cell drains to itself) and the edge mask."""
    cols = z.shape[1]
    high = np.where(valid, z, np.inf)
    best = np.zeros(z.shape)
    drop = np.empty(z.shape)
    receivers = np.arange(z.size, dtype=np.int64)
    edge = np.zeros(z.shape, bool)  # touches the grid edge or NoData
    for sr, sc in _STEPS:
        neighbour_valid = _shifted(valid, sr, sc, False)
        edge |= ~neighbour_valid
        with np.errstate(invalid="ignore"):  # inf - inf on NoData
            np.subtract(high, _shifted(high, sr, sc, np.inf), out=drop)
        drop /= math.hypot(sr * dy, sc * dx)
        better = neighbour_valid
        better &= drop > best
        np.copyto(best, drop, where=better)
        cells = np.flatnonzero(better)
        receivers[cells] = cells + (sr * cols + sc)
    del high, best, drop
    edge &= valid
    nodata = np.flatnonzero(~valid)
    receivers[nodata] = nodata
    return receivers, edge.ravel()


def _pit_labels(receivers):
    """The pit each cell drains to (pointer jumping)."""
    root = receivers.copy()
    while True:
        nxt = root[root]
        if np.array_equal(nxt, root):
            return root
        root = nxt


def _lowest_pass(a, b, height, cell_a, cell_b, count):
    """The first entry of the lowest height for each basin pair ``(a, b)``, with ``a < b``."""
    key = a * count + b
    order = np.lexsort((height, key))  # stable: the first of equal heights wins
    key = key[order]
    first = np.ones(key.size, bool)
    first[1:] = key[1:] != key[:-1]
    del key
    pick = order[first]
    return a[pick], b[pick], height[pick], cell_a[pick], cell_b[pick]


def _basin_edges(z, valid, basin, cols):
    """Lowest pass between each pair of touching basins.

    Returns ``(a, b, height, cell_a, cell_b)`` arrays, one entry per pair; the
    height of a pass is the higher of its two cells. The passes of each
    neighbour direction are cut down to one per pair first, so that the cell
    pairs of only one direction are held at a time.
    """
    flat_z = z.ravel()
    rows = z.size // cols
    grid = basin.reshape(rows, cols)
    count = int(basin.max()) + 1 if basin.size else 0
    parts = []
    for sr, sc in ((0, 1), (1, -1), (1, 0), (1, 1)):  # each neighbour pair once
        # Views of the cells and of their neighbours, so that no index grid is made.
        r0, r1, c0, c1 = max(0, -sr), rows - max(0, sr), max(0, -sc), cols - max(0, sc)
        keep = valid[r0:r1, c0:c1] & valid[r0 + sr:r1 + sr, c0 + sc:c1 + sc]
        keep &= grid[r0:r1, c0:c1] != grid[r0 + sr:r1 + sr, c0 + sc:c1 + sc]
        r, c = np.nonzero(keep)  # row by row, as a ravelled grid
        del keep
        cell_a = (r + r0).astype(np.int64) * cols + (c + c0)
        del r, c
        cell_b = cell_a + (sr * cols + sc)
        height = np.maximum(flat_z[cell_a], flat_z[cell_b])
        a, b = basin[cell_a], basin[cell_b]
        swap = a > b
        a[swap], b[swap] = b[swap], a[swap]
        cell_a[swap], cell_b[swap] = cell_b[swap], cell_a[swap]
        del swap
        parts.append(_lowest_pass(a, b, height, cell_a, cell_b, count))
        del a, b, height, cell_a, cell_b
    # In direction order, so the first of equal heights is the same as in one pass over all.
    joined = [np.concatenate([part[i] for part in parts]) for i in range(5)]
    del parts
    return _lowest_pass(*joined, count)


def _basin_graph(z, valid, basin, cols, count):
    """Basin-to-basin passes grouped by source basin, as memoryviews."""
    a, b, height, cell_a, cell_b = _basin_edges(z, valid, basin, cols)
    # Both directions, grouped by the basin they leave.
    src = np.concatenate([a, b])
    order = np.argsort(src, kind="stable")
    start = memoryview(np.searchsorted(src[order], np.arange(count + 1)).astype(np.int64))
    del src
    # Memory views, not lists: an element is read as a Python number, and nothing is copied.
    dst = memoryview(np.concatenate([b, a])[order])
    del a, b
    src_cell = memoryview(np.concatenate([cell_a, cell_b])[order])
    dst_cell = memoryview(np.concatenate([cell_b, cell_a])[order])
    del cell_a, cell_b
    heights = memoryview(np.concatenate([height, height])[order])
    del height, order
    return start, dst, src_cell, dst_cell, heights


def _flood_basins(flat_z, edge_cells, edge_basins, count, start, dst, src_cell, dst_cell, heights):
    """Priority flood over basins from the grid edge; returns ``(done, spill_in, spill_out)``."""
    # Spilling out of the grid: from each edge cell, at its own height.
    heap = []
    seq = 0
    for cell, basin_id in zip(edge_cells, edge_basins):
        heap.append((float(flat_z[cell]), seq, basin_id, cell, -1))
        seq += 1
    heapq.heapify(heap)
    done = bytearray(count)
    spill_in = memoryview(np.zeros(count, dtype=np.int64))  # cell of the basin the water leaves through
    spill_out = memoryview(np.zeros(count, dtype=np.int64))  # cell it goes to (-1: out of the grid)
    while heap:
        _, _, here, cell_in, cell_out = heapq.heappop(heap)
        if done[here]:
            continue
        done[here] = 1
        spill_in[here], spill_out[here] = cell_in, cell_out
        for k in range(start[here], start[here + 1]):
            there = dst[k]
            if not done[there]:
                # Leaving ``there`` into ``here`` through the pass of the pair.
                heapq.heappush(heap, (heights[k], seq, there, dst_cell[k], src_cell[k]))
                seq += 1
    return done, spill_in, spill_out


def _reverse_spill_paths(receivers, count, done, spill_in, spill_out):
    """Reverse each basin's path from its pit up to its spill cell."""
    routed = receivers.copy()
    old = memoryview(receivers)
    for here in range(count):
        if not done[here]:
            continue
        cell = spill_in[here]
        path = [cell]
        while old[cell] != cell:
            cell = old[cell]
            path.append(cell)
        for upper, lower in zip(path, path[1:]):
            routed[lower] = upper  # reversed: from the pit back up to the spill cell
        out = spill_out[here]
        routed[path[0]] = path[0] if out < 0 else out
    return routed


def _route_pits(z, valid, receivers, edge, cols):
    """Receivers with every pit drained out through its spill point (see the module notes)."""
    flat_z = z.ravel()
    pits = np.flatnonzero((receivers == np.arange(z.size, dtype=np.int64)) & valid.ravel())
    count = pits.size
    if count == 0:
        return receivers
    basin = np.full(z.size, -1, dtype=np.int64)
    basin[pits] = np.arange(count)
    basin = basin[_pit_labels(receivers)]  # -1 on NoData
    del pits

    start, dst, src_cell, dst_cell, heights = _basin_graph(z, valid, basin, cols, count)
    edge_cells = np.flatnonzero(edge).tolist()
    edge_basins = basin[edge_cells].tolist()
    del basin
    done, spill_in, spill_out = _flood_basins(
        flat_z, edge_cells, edge_basins, count, start, dst, src_cell, dst_cell, heights
    )
    return _reverse_spill_paths(receivers, count, done, spill_in, spill_out)


def flow_accumulation(z, valid=None, dx=1.0, dy=1.0):
    """D8 receivers with the pits routed out, and the number of cells draining through each cell.

    Args:
        z (numpy.ndarray): Elevations (2-D).
        valid (numpy.ndarray, optional): False on NoData cells; default: finite cells.
        dx, dy (float): Cell size (map units).

    Returns:
        tuple: ``(receivers, accumulation)`` as flat arrays; a cell that drains
        out of the grid, and every NoData cell, is its own receiver. NoData
        cells have accumulation 0.
    """
    z = np.asarray(z, dtype=np.float64)
    valid = np.isfinite(z) if valid is None else (np.asarray(valid, bool) & np.isfinite(z))
    cols = z.shape[1]
    receivers, edge = _steepest_receivers(z, valid, abs(dx), abs(dy))
    receivers = _route_pits(z, valid, receivers, edge, cols)

    flat_valid = valid.ravel()
    index = np.arange(z.size, dtype=np.int64)
    moving = flat_valid & (receivers != index)
    accumulation = flat_valid.astype(np.int64)
    pending = np.bincount(receivers[moving], minlength=z.size)
    front = np.flatnonzero(flat_valid & (pending == 0))
    while front.size:
        front = front[moving[front]]
        if not front.size:
            break
        targets = receivers[front]
        np.add.at(accumulation, targets, accumulation[front])
        np.subtract.at(pending, targets, 1)
        targets = np.unique(targets)
        front = targets[pending[targets] == 0]
    return receivers, accumulation


def slope_degrees(z, valid, dx, dy):
    """Slope of each cell in degrees (NaN next to NoData)."""
    z = np.where(valid, np.asarray(z, dtype=np.float64), np.nan)
    if min(z.shape) < 2:
        return np.zeros(z.shape)
    dz_dy, dz_dx = np.gradient(z, abs(dy), abs(dx))
    return np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))


def _even_out_runs(lines, keep, cells):
    """``keep`` with short flat gaps filled, then short kept pieces dropped, along each line.

    A gap counts only between two kept parts (not at a head or an end).
    """
    keep = keep.copy()
    for fill in (True, False):
        for line in lines:
            flags = keep[line]
            change = np.flatnonzero(flags[1:] != flags[:-1]) + 1
            bounds = [0, *change.tolist(), len(line)]
            for a, b in zip(bounds[:-1], bounds[1:]):
                if b - a >= cells or bool(flags[a]) == fill:
                    continue
                if fill and (a == 0 or b == len(line)):
                    continue
                keep[line[a:b]] = fill
    return keep


def trace_lines(receivers, stream):
    """Stream cells as lines of flat indices, split at confluences.

    A line runs from a head or a confluence down to the next confluence (which
    it includes, so the network stays joined) or to its last stream cell.
    """
    stream = np.asarray(stream, bool).ravel()
    index = np.arange(stream.size, dtype=np.int64)
    down = np.where(stream & stream[receivers] & (receivers != index), receivers, -1)
    donors = np.bincount(down[down >= 0], minlength=stream.size)
    down_list = down.tolist()
    donors_list = donors.tolist()
    lines = []
    for cell in np.flatnonzero(stream & (donors != 1)).tolist():
        line = [cell]
        nxt = down_list[cell]
        while nxt >= 0:
            line.append(nxt)
            if donors_list[nxt] != 1:
                break
            nxt = down_list[nxt]
        lines.append(line)
    return lines


def _read_dem_for_streams(dem_path, allow_large):
    """Open ``dem_path``, check cell limit, and return ``(z, valid, gt, dx, dy, wkt)``."""
    source = gdal.Open(dem_path)
    if source is None:
        raise RuntimeError(f"DEM を読めません: {dem_path}")
    if not allow_large:
        check_stream_size(source.RasterXSize * source.RasterYSize)
    band = source.GetRasterBand(1)
    z = band.ReadAsArray().astype(np.float64)
    nodata = band.GetNoDataValue()
    valid = np.isfinite(z)
    if nodata is not None:
        valid &= z != nodata
    gt = source.GetGeoTransform()
    # Width and height of a cell, also on a rotated grid (gt[2] and gt[4] not 0).
    dx, dy = math.hypot(gt[1], gt[4]), math.hypot(gt[2], gt[5])
    wkt = source.GetProjection()
    source = band = None
    return z, valid, gt, dx, dy, wkt


def _write_stream_gpkg(out_path, layer_name, wkt, gt, cols, lines, accumulation, cell_area, tolerance):
    """Write simplified stream ``lines`` to a new GeoPackage and return the feature count."""
    srs = osr.SpatialReference()
    if wkt:
        srs.ImportFromWkt(wkt)
    if os.path.exists(out_path):
        ogr.GetDriverByName("GPKG").DeleteDataSource(out_path)
    target = ogr.GetDriverByName("GPKG").CreateDataSource(out_path)
    if target is None:
        raise RuntimeError(f"沢のファイルを作れません: {out_path}")
    layer = target.CreateLayer(layer_name, srs=srs, geom_type=ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn(AREA_FIELD, ogr.OFTReal))
    written = 0
    layer.StartTransaction()
    for line in lines:
        if len(line) < 2:
            continue
        cells = np.asarray(line)
        xs = gt[0] + (cells % cols + 0.5) * gt[1] + (cells // cols + 0.5) * gt[2]
        ys = gt[3] + (cells % cols + 0.5) * gt[4] + (cells // cols + 0.5) * gt[5]
        geometry = ogr.Geometry(ogr.wkbLineString)
        for x, y in zip(xs.tolist(), ys.tolist()):
            geometry.AddPoint_2D(x, y)
        geometry = geometry.Simplify(tolerance)
        if geometry is None or geometry.IsEmpty():
            continue
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField(0, round(float(accumulation[line[-1]]) * cell_area / 10000.0, 4))
        feature.SetGeometry(geometry)
        layer.CreateFeature(feature)
        written += 1
    layer.CommitTransaction()
    target.FlushCache()
    layer = target = None
    return written


def extract_streams(
    dem_path,
    out_path,
    threshold_ha=STREAM_THRESHOLD_HA,
    min_slope=STREAM_MIN_SLOPE,
    layer_name="streams",
    allow_large=False,
):
    """Write the stream lines of a metre-based DEM into a new GeoPackage.

    Only the DEM is looked at: a stream that comes in from outside it is cut at
    its edge, and the water from outside is not counted.

    Args:
        dem_path (str): DEM in a projected CRS (metres).
        out_path (str): Output ``.gpkg``.
        threshold_ha (float): Smallest catchment area of a stream, in hectares.
            An area, so the network does not change with the cell size.
        min_slope (float): Cells flatter than this (degrees) get no stream; 0 keeps all.
        layer_name (str): Layer name in the GeoPackage.
        allow_large (bool): Run even over ``MAX_STREAM_CELLS`` cells.

    Returns:
        int: Number of lines written (the file is made even when it is 0).

    Raises:
        ValueError: The threshold is not positive.
        StreamSizeError: More than ``MAX_STREAM_CELLS`` cells without ``allow_large``.
        RuntimeError: The DEM cannot be read.
    """
    if not threshold_ha or threshold_ha <= 0:
        raise ValueError("沢の集水面積閾値は 0 より大きくしてください。")
    z, valid, gt, dx, dy, wkt = _read_dem_for_streams(dem_path, allow_large)

    receivers, accumulation = flow_accumulation(z, valid, dx, dy)
    cell_area = dx * dy
    stream = valid.ravel() & (accumulation * cell_area >= threshold_ha * 10000.0)
    if min_slope and min_slope > 0:
        steep = np.nan_to_num(slope_degrees(z, valid, dx, dy), nan=-1.0).ravel() >= min_slope
        run = max(1, int(round(MIN_RUN_M / max(dx, dy))))
        stream = _even_out_runs(trace_lines(receivers, stream), stream & steep, run)
    lines = trace_lines(receivers, stream)

    tolerance = max(dx, dy)  # one cell: removes the D8 stair steps
    return _write_stream_gpkg(
        out_path, layer_name, wkt, gt, z.shape[1], lines, accumulation, cell_area, tolerance
    )
