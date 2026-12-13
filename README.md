# GeolRouteMapper

**GeolRouteMapper** is a QGIS 3.28+ plugin for geological field survey preparation, structural boundary modeling ($\Delta Z = 0$), hypothesis comparison, and offline mobile map export.

[日本語版 README (README.ja.md)](README.ja.md)

Road source: by default GSI vector tiles (experimental, Japan only) are tried first, then OpenStreetMap. You can reverse the order. Credit the source when sharing maps.

## Network access and privacy

- **Roads** (on by default): the plugin downloads them from GSI (`cyberjapandata.gsi.go.jp`) or the Overpass API (`overpass-api.de`, `overpass.kumi.systems`). These services learn the area you are mapping (tile numbers or the latitude/longitude box) and your IP address. Untick "道路を取得する" to send nothing.
- Nothing else is sent, and nothing is sent to the developer.
- **Review records** contain screenshots, inputs, file paths, and layer names. Passwords in layer sources are masked, but check the folder before sharing it.

## Before using a model in the field

- **Magnetic declination**: if strikes were read against magnetic north, enter the declination (west positive). Leave 0 if the clinometer is already corrected. Grid convergence of the DEM CRS is corrected automatically.
- **Misfit**: `misfit_m` in each trial's `Outcrops_*` layer is outcrop elevation minus modeled surface elevation.
- **Input**: outcrop input is stored in the QGIS project; save the project before closing.
- **Outputs**: written to `<project>_geol/`, including one stratum raster per trial.

## Features

1. **Automated Survey Basemap Generation (`core/basemap_generator.py`)**
   - Automatically reprojects geographic-CRS DEMs to the local WGS 84 UTM zone (`ensure_projected_dem()`).
   - Generates styled contours (`gdal:contour` + `QgsRuleBasedRenderer` for 50 m index / 10 m intermediate contours), hillshade (`gdal:hillshade`, 40% opacity), GRASS stream networks (`r.fill.dir` → `r.watershed` → `r.to.vect` with sink-filled DEM caching), and OSM roads via Overpass API (retries a mirror on failure, then falls back to a local GeoJSON / GML / GeoPackage / Shapefile / FlatGeobuf file, clipped to the DEM extent and converted to the DEM CRS). Streams can skip flat plains (slope threshold, default 2°), and contours carry periodic elevation labels (index only / all / none).
   - Adds one `Basemap` group (roads, streams, contours, hillshade from top); the contour colour (ten presets, black by default, applied to the elevation labels too) and the stream and road colours and opacity can be changed afterwards.

2. **Geological Structure Modeling & Hypothesis Comparison (`core/structure_modeler.py`)**
   - **Planar (monoclinal) model**: Computes stratum elevation $Z_{\text{stratum}}(x, y)$ from a reference outcrop $(x_0, y_0, z_0)$ and Right-Hand Rule (RHR) strike (`0–360°`) & dip (`0–90°`), guarding against horizontal/vertical singularities.
   - **Curved (folded) model**: Supports dip-constrained inverse-distance weighted least-squares tangent-plane blending (`create_dip_constrained_stratum_raster`) as well as coordinate-based `scipy.interpolate.Rbf` (`thin_plate`, `multiquadric`, `cubic`, `linear`).
   - Extracts stratum contours and geological boundaries ($\Delta Z = Z_{\text{terrain}} - Z_{\text{stratum}} = 0$), plus 2-point cross-section profiles (`extract_cross_section_profile()`).
   - Shows a **cross-section profile** (terrain, stratum surface and ΔZ = 0 crossings) for the selected hypothesis from a two-point section line (typed or clicked on the map) with Matplotlib, and saves it as CSV.
   - Registers each run as `Trial_NN_<model_name>` with exclusive visibility toggling and automatic parameter persistence to `geol_trials/trial_NN.json` (with UI reload & redraw).

3. **Two-Stage Mobile App Export (`core/exporter.py`)**
   - **Vector export**: Batch-exports visible vector layers to `EPSG:4326` UTF-8 **GeoJSON** or **FlatGeobuf** via `QgsVectorFileWriter.writeAsVectorFormatV3`, attaching `stroke_color`, `stroke_width`, and `stratum_name` attributes.
   - **Offline MBTiles export**: Packages visible map layers into a single `.mbtiles` file (default Z12–Z20) via `native:tilesxyzmbtiles` / `qgis:tilesxyzmbtiles`.

## Usage: from adding a DEM to generating the basemap

The same steps are shown in the panel via the **"使い方 / DEM の追加方法"** button on tab `1. ベースマップ`.

1. **Get a DEM**: GSI "Fundamental Geospatial Data – DEM" (Japan, 5 m / 10 m; JPGIS (GML) must be converted to GeoTIFF), or JAXA ALOS AW3D30 / Copernicus DEM (GeoTIFF). Combine several tiles with *Build Virtual Raster*.
2. **Add it to QGIS**: **Layer → Add Layer → Add Raster Layer** (`Ctrl+Shift+R`), then check the CRS and value range in the layer properties.
3. **CRS**: a geographic-CRS (degrees) DEM is reprojected to UTM automatically; no preparation is needed.
4. **Generate**: pick the DEM under "入力DEM", set the intervals, stream threshold, flat-terrain slope threshold, elevation labels and contour colour, then press "ベースマップを生成".

A detailed field workflow with Mermaid diagrams is in the [Japanese README](README.ja.md#地質調査のワークフロー).

## Requirements

- **QGIS**: 3.28 LTR or later (tested on QGIS 3.44.15 LTR with PyQt5, GDAL, GRASS, NumPy, SciPy).

## Installation

### Quick Install & Test (Windows)

Run `reinstall.bat` (or `reinstall.ps1`):

```powershell
.\reinstall.ps1
# Optional: specify a QGIS profile or skip tests
.\reinstall.ps1 -Profile my_profile
.\reinstall.ps1 -SkipTests
```

This runs unit tests (`tests/test_structure_modeler.py`), deploys the plugin to `%APPDATA%\QGIS\QGIS3\profiles\<Profile>\python\plugins\geol_route_mapper`, and packages `dist/geol_route_mapper.zip`.

### Install from ZIP (All Platforms)

1. In QGIS, open **Plugins → Manage and Install Plugins… → Install from ZIP**.
2. Select `dist/geol_route_mapper.zip`.
3. Enable **GeolRouteMapper** and open it from the Plugins menu or toolbar.

## Testing

```powershell
& "C:\Program Files\QGIS 3.44.15\bin\python-qgis-ltr.bat" -m unittest discover -s tests -v
```

## Project Structure

- `__init__.py`, `plugin_main.py` — QGIS plugin entry point and dock lifecycle
- `core/basemap_generator.py` — Contours, hillshade, GRASS streams, Overpass/local roads, layer group setup
- `core/structure_modeler.py` — RHR normal conversion, planar & dip-constrained/RBF models, $\Delta Z = 0$ extraction, cross-section profile, trial JSON persistence
- `core/exporter.py` — Styled GeoJSON / FlatGeobuf (`writeAsVectorFormatV3`) and MBTiles export
- `core/utils.py` — Logging, message bar notifications, Processing algorithm resolver, UTM auto-reprojection
- `ui/profile_dialog.py`, `core/profile_plot.py` — Cross-section profile dialog and CSV export
- `ui/guide.py` — DEM setup guide dialog
- `icons/icon.svg` — Plugin icon
- `ui/main_dock.py` — 3-tab DockWidget UI (`1. ベースマップ`, `2. 地層モデル`, `3. 出力`)
- `tests/` — Unit tests (`test_stream_mask.py`: flat-terrain stream masking, `test_contour_labels.py`: elevation labels, `test_roads.py`: road fetching and fallback, `test_exporter_fields.py`: field creation)
- `tests/test_structure_modeler.py` — Unit tests (Rule of Vs, dip-constrained profile, UTM reprojection, vector/MBTiles export, JSON round-trip)
- `reinstall.bat`, `reinstall.ps1` — Test, deploy, and ZIP packaging scripts

## License

MIT License. See [LICENSE](LICENSE).

## Additional structure modeling features

- Strike/dip also accepts Japanese quadrant notation such as `N30E 50W` (enter declination-corrected values).
- Basemap, modeling and MBTiles export can be limited to a dragged, typed or current-view rectangle. Streams are accumulated inside the rectangle only, so they differ near its edges.
- Import outcrops from selected point features; missing elevations are read from the DEM.
- Outcrops can also be picked on the map, with the DEM cell value as elevation.
- Basemap layers, modeling results and trial JSON are stored in `<project>_geol/` beside the project (a plugin folder for unsaved projects). Earlier files are never overwritten and remain after layers are removed.
- The input DEM is chosen once at the top of the panel; hillshades, images and tile maps are not offered.
- "Review record" saves screenshots, panel inputs, layers and recent messages to `<project>_geol/review/<time>/`. Screenshots include the map and file names.
- Contours are black, streams blue and roads red (streams and roads 10% transparent).
- Pick the model from a dropdown. Trials are nested in `Model_<name>` groups; beyond the per-model limit (default 5, 0 = unlimited) the oldest are removed from the map, except pinned ones. Trial JSON files are kept.
- Enter outcrop positions as latitude/longitude (decimal or DMS; a pasted "lat, lon" pair is split), or switch to DEM coordinates in metres.
- Two-point local interpolation with adjustable bending, and a gradient-constrained RBF.
- Use a drawn line as a structure contour.
- Optional rectangle range, elevation limits, and intersection points with terrain contours.
