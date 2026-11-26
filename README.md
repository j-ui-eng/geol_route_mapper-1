# GeolRouteMapper

**GeolRouteMapper** is a QGIS 3.28+ plugin for geological field survey preparation, structural boundary modeling ($\Delta Z = 0$), hypothesis comparison, and offline mobile map export.

[日本語版 README (README.ja.md)](README.ja.md)

## Features

1. **Automated Survey Basemap Generation (`core/basemap_generator.py`)**
   - Automatically reprojects geographic-CRS DEMs to the local WGS 84 UTM zone (`ensure_projected_dem()`).
   - Generates styled contours (`gdal:contour` + `QgsRuleBasedRenderer` for 50 m index / 10 m intermediate contours), hillshade (`gdal:hillshade`, 40% opacity), GRASS stream networks (`r.fill.dir` → `r.watershed` → `r.to.vect` with sink-filled DEM caching), and OSM roads via Overpass API (15 s timeout with local GeoJSON/GML fallback).
   - Organizes layers into two groups: `ベースマップ_等高線のみ` and `ベースマップ_沢・道入り`.

2. **Geological Structure Modeling & Hypothesis Comparison (`core/structure_modeler.py`)**
   - **Planar (monoclinal) model**: Computes stratum elevation $Z_{\text{stratum}}(x, y)$ from a reference outcrop $(x_0, y_0, z_0)$ and Right-Hand Rule (RHR) strike (`0–360°`) & dip (`0–90°`), guarding against horizontal/vertical singularities.
   - **Curved (folded) model**: Supports dip-constrained inverse-distance weighted least-squares tangent-plane blending (`create_dip_constrained_stratum_raster`) as well as coordinate-based `scipy.interpolate.Rbf` (`thin_plate`, `multiquadric`, `cubic`, `linear`).
   - Extracts stratum contours and geological boundaries ($\Delta Z = Z_{\text{terrain}} - Z_{\text{stratum}} = 0$), plus 2-point cross-section profiles (`extract_cross_section_profile()`).
   - Registers each run as `試行_NN_<model_name>` with exclusive visibility toggling and automatic parameter persistence to `geol_trials/trial_NN.json` (with UI reload & redraw).

3. **Two-Stage Mobile App Export (`core/exporter.py`)**
   - **Vector export**: Batch-exports visible vector layers to `EPSG:4326` UTF-8 **GeoJSON** or **FlatGeobuf** via `QgsVectorFileWriter.writeAsVectorFormatV3`, attaching `stroke_color`, `stroke_width`, and `stratum_name` attributes.
   - **Offline MBTiles export**: Packages visible map layers into a single `.mbtiles` file (default Z12–Z17) via `native:tilesxyzmbtiles` / `qgis:tilesxyzmbtiles`.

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
- `core/basemap_generator.py` — Contours, hillshade, GRASS streams, Overpass/local roads, 2-group setup
- `core/structure_modeler.py` — RHR normal conversion, planar & dip-constrained/RBF models, $\Delta Z = 0$ extraction, cross-section profile, trial JSON persistence
- `core/exporter.py` — Styled GeoJSON / FlatGeobuf (`writeAsVectorFormatV3`) and MBTiles export
- `core/utils.py` — Logging, message bar notifications, Processing algorithm resolver, UTM auto-reprojection
- `ui/main_dock.py` — 3-tab DockWidget UI (`1. ベースマップ生成`, `2. 地層等高線・境界線試行`, `3. アプリ出力`)
- `tests/test_structure_modeler.py` — Unit tests (Rule of Vs, dip-constrained profile, UTM reprojection, vector/MBTiles export, JSON round-trip)
- `reinstall.bat`, `reinstall.ps1` — Test, deploy, and ZIP packaging scripts
