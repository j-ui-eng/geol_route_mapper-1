# -*- coding: utf-8 -*-
"""Programmatic Python API for controlling GeolRouteMapper from scripts or QGIS_code."""

import os

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapLayer,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)

from . import trial_groups
from .exporter import export_layers_to_vector, export_to_mbtiles
from .persistence import outputs_dir
from .road_credit import credits_of, write_mbtiles_attribution
from .trials import default_trials_dir, load_trial_json
from .utils import ensure_projected_dem


class GeolRouteMapperAPI:
    """Non-blocking facade over GeolRouteMapperPlugin and its DockWidget."""

    def __init__(self, plugin):
        self._plugin = plugin

    def _dock(self):
        dock = getattr(self._plugin, "dock_widget", None)
        if dock is None:
            raise RuntimeError("GeolRouteMapper dock widget is not initialized.")
        return dock

    def _resolve_dem(self, dem=None):
        dock = self._dock()
        if dem is None:
            current = dock.dem_combo.currentLayer()
            if current is None:
                raise ValueError("No DEM layer is selected. Pass dem=<layer or name>.")
            return current
        if isinstance(dem, QgsMapLayer):
            dock.dem_combo.setLayer(dem)
            return dem
        project = QgsProject.instance()
        layer = project.mapLayer(str(dem))
        if layer is None:
            matches = project.mapLayersByName(str(dem))
            if len(matches) == 1:
                layer = matches[0]
            elif len(matches) > 1:
                raise ValueError(f"Ambiguous DEM layer name '{dem}'; pass layer ID instead.")
            else:
                lowered = str(dem).casefold()
                ci = [l for l in project.mapLayers().values() if l.name().casefold() == lowered]
                if len(ci) == 1:
                    layer = ci[0]
        if not isinstance(layer, QgsRasterLayer):
            raise KeyError(f"DEM raster layer '{dem}' not found.")
        dock.dem_combo.setLayer(layer)
        return layer

    @staticmethod
    def _to_rect(extent):
        if extent is None:
            return None
        if isinstance(extent, QgsRectangle):
            return extent
        if len(extent) == 4:
            return QgsRectangle(float(extent[0]), float(extent[1]), float(extent[2]), float(extent[3]))
        raise ValueError("extent must be a QgsRectangle or [xmin, ymin, xmax, ymax].")

    def show_dock(self):
        """Show and raise the GeolRouteMapper dock widget."""
        dock = self._dock()
        dock.show()
        dock.raise_()
        return True

    def hide_dock(self):
        """Hide the GeolRouteMapper dock widget."""
        self._dock().hide()
        return True

    def set_tab(self, index):
        """Switch active dock tab (0: Basemap, 1: Structure, 2: Export)."""
        dock = self._dock()
        if not (0 <= int(index) < dock.tabs.count()):
            raise ValueError(f"Tab index {index} out of range (0..{dock.tabs.count() - 1}).")
        dock.tabs.setCurrentIndex(int(index))
        return dock.tabs.tabText(int(index))

    def set_dem(self, dem):
        """Select the active input DEM layer by layer object, ID, or name."""
        layer = self._resolve_dem(dem)
        return {"id": layer.id(), "name": layer.name(), "crs": layer.crs().authid()}

    def list_trials(self):
        """Return existing model groups, trial names, and the active trial name."""
        dock = self._dock()
        root = QgsProject.instance().layerTreeRoot()
        trials = [group.name() for group in trial_groups.list_trials(root)]
        return {"active_trial": dock._active_trial, "trials": trials}

    def get_state(self):
        """Return current GeolRouteMapper panel state, available DEMs, and trials."""
        dock = self._dock()
        layer = dock.dem_combo.currentLayer()
        state = {
            "tab": dock.tabs.tabText(dock.tabs.currentIndex()),
            "dem": None if layer is None else layer.name(),
            "active_trial": dock._active_trial,
        }
        dems = [
            {"id": l.id(), "name": l.name(), "crs": l.crs().authid()}
            for l in QgsProject.instance().mapLayers().values()
            if dock._is_dem(l)
        ]
        state["dem_layers"] = dems
        state["trials"] = self.list_trials()
        state["dock_visible"] = bool(dock.isVisible())
        return state

    def describe(self):
        """Return a compact summary of available API methods."""
        return {
            "show_dock()": "Show the GeolRouteMapper dock",
            "hide_dock()": "Hide the GeolRouteMapper dock",
            "set_tab(index)": "Switch tab (0=Basemap, 1=Structure, 2=Export)",
            "set_dem(dem)": "Select input DEM by layer, ID, or name",
            "get_state()": "Return panel inputs, available DEMs, and trials",
            "generate_basemap(...)": "Generate contours, hillshade, streams, and roads",
            "run_planar_model(...)": "Run planar stratum model (x0/y0 or lat/lon, z0, strike_deg, dip_deg)",
            "run_curved_model(...)": "Run curved stratum model (thin_plate, dip_constrained, two_point_hermite, busk_arc, hermite_rbf, etc.)",
            "list_trials()": "List Trial_* names and the active trial",
            "select_trial(trial_name)": "Exclusively show a trial group on the map",
            "delete_trial(trial_name)": "Remove a trial group from the map (keeps JSON)",
            "load_trial_json(json_path, dem=None)": "Load and redraw a saved trial JSON",
            "export_vector(output_dir, layers, driver='GeoJSON')": "Export the named vector layers to GeoJSON or FlatGeobuf",
            "export_mbtiles(output_path, ...)": "Export visible layers to offline MBTiles",
        }

    def generate_basemap(
        self,
        dem=None,
        contour_interval=None,
        index_interval=None,
        label_mode=None,
        extract_streams=None,
        stream_threshold_ha=None,
        stream_min_slope=None,
        add_hillshade=None,
        fetch_roads=None,
        road_source=None,
        extent=None,
        crs=None,
    ):
        """Configure basemap options and generate the Basemap layer group."""
        dock = self._dock()
        dem_layer = self._resolve_dem(dem)

        if contour_interval is not None:
            dock.bm_contour_interval.setValue(float(contour_interval))
        if index_interval is not None:
            dock.bm_index_interval.setValue(float(index_interval))
        if label_mode is not None:
            idx = dock.bm_label_mode.findData(label_mode)
            if idx < 0:
                raise ValueError(f"Unknown label_mode '{label_mode}'.")
            dock.bm_label_mode.setCurrentIndex(idx)
        if extract_streams is not None:
            dock.bm_extract_streams.setChecked(bool(extract_streams))
        if stream_threshold_ha is not None:
            dock.bm_stream_threshold.setValue(float(stream_threshold_ha))
        if stream_min_slope is not None:
            dock.bm_stream_min_slope.setValue(float(stream_min_slope))
        if add_hillshade is not None:
            dock.bm_add_hillshade.setChecked(bool(add_hillshade))
        if fetch_roads is not None:
            dock.bm_fetch_roads.setChecked(bool(fetch_roads))
        if road_source is not None:
            idx = dock.bm_road_source.findData(road_source)
            if idx < 0:
                raise ValueError(f"Unknown road_source '{road_source}'.")
            dock.bm_road_source.setCurrentIndex(idx)
        if extent is not None:
            rect = self._to_rect(extent)
            authid = crs or dem_layer.crs().authid()
            dock.bm_range.set_extent(rect, authid)

        dock._on_generate_basemap()
        root = QgsProject.instance().layerTreeRoot()
        bm_group = root.findGroup("Basemap")
        layers = [n.layer().name() for n in bm_group.findLayers() if n.layer()] if bm_group else []
        return {"dem": dem_layer.name(), "basemap_layers": layers}

    def _apply_common_model_options(
        self,
        dock,
        dem_layer,
        contour_interval=None,
        declination_west_deg=None,
        extent=None,
        crs=None,
    ):
        if contour_interval is not None:
            dock.st_contour_interval.setValue(float(contour_interval))
        if declination_west_deg is not None:
            dock.st_declination.setValue(float(declination_west_deg))
        if extent is not None:
            rect = self._to_rect(extent)
            authid = crs or dem_layer.crs().authid()
            dock.rg_range.set_extent(rect, authid)

    def run_planar_model(
        self,
        dem=None,
        model_name=None,
        x0=None,
        y0=None,
        z0=None,
        strike_deg=None,
        dip_deg=None,
        lat=None,
        lon=None,
        contour_interval=None,
        declination_west_deg=None,
        extent=None,
        crs=None,
        save_json=True,
    ):
        """Run a planar (monoclinal) geological structure model and register its trial group."""
        dock = self._dock()
        dem_layer = self._resolve_dem(dem)
        proj_dem = ensure_projected_dem(dem_layer, iface=dock.iface)
        dock.st_radio_planar.setChecked(True)
        self._apply_common_model_options(
            dock,
            dem_layer,
            contour_interval=contour_interval,
            declination_west_deg=declination_west_deg,
            extent=extent,
            crs=crs,
        )

        if lat is not None and lon is not None:
            x0, y0 = dock._latlon_to_xy(float(lat), float(lon), proj_dem.crs())
        elif x0 is None or y0 is None:
            x0, y0 = dock._planar_origin()

        z_val = float(z0) if z0 is not None else dock.pl_z0.value()
        strike_val = float(strike_deg) if strike_deg is not None else dock.pl_strike.value()
        dip_val = float(dip_deg) if dip_deg is not None else dock.pl_dip.value()
        name = (model_name or dock.st_model_name.currentText() or "hypothesis").strip()

        trial_data = {
            "model_name": name,
            "mode": "planar",
            "contour_interval": dock.st_contour_interval.value(),
            "params": {
                "x0": float(x0),
                "y0": float(y0),
                "z0": z_val,
                "strike_deg": strike_val,
                "dip_deg": dip_val,
            },
            "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
        }
        dock._add_range_settings(trial_data, dem_layer)
        dock._add_latlon(trial_data)
        dock._add_azimuth_correction(trial_data)
        group_name = dock._execute_structure_trial(dem_layer, trial_data, save_json=save_json)
        return {
            "group_name": group_name,
            "active_trial": dock._active_trial,
            "mode": "planar",
            "params": trial_data["params"],
        }

    def run_curved_model(
        self,
        dem=None,
        model_name=None,
        control_points=None,
        outcrop_attitudes=None,
        contour_interval=None,
        declination_west_deg=None,
        extent=None,
        crs=None,
        save_json=True,
    ):
        """Run a curved/folded geological structure model and register its trial group."""
        dock = self._dock()
        dem_layer = self._resolve_dem(dem)
        dock.st_radio_curved.setChecked(True)
        self._apply_common_model_options(
            dock,
            dem_layer,
            contour_interval=contour_interval,
            declination_west_deg=declination_west_deg,
            extent=extent,
            crs=crs,
        )

        if control_points is None and outcrop_attitudes is None:
            pts, attitudes = dock._read_curved_rows(require_attitudes=True)
        else:
            attitudes = [list(a) for a in (outcrop_attitudes or [])]
            if control_points is not None:
                pts = [list(p) for p in control_points]
            else:
                pts = [[a[0], a[1], a[2]] for a in attitudes]

        name = (model_name or dock.st_model_name.currentText() or "hypothesis").strip()
        trial_data = {
            "model_name": name,
            "mode": "curved",
            "contour_interval": dock.st_contour_interval.value(),
            "params": {
                "interpolation": "dip_constrained",
                "control_points": pts,
                "outcrop_attitudes": attitudes,
            },
            "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
        }
        dock._add_range_settings(trial_data, dem_layer)
        dock._add_latlon(trial_data)
        dock._add_azimuth_correction(trial_data)
        group_name = dock._execute_structure_trial(dem_layer, trial_data, save_json=save_json)
        return {
            "group_name": group_name,
            "active_trial": dock._active_trial,
            "mode": "curved",
            "interpolation": "dip_constrained",
        }

    def select_trial(self, trial_name):
        """Set a trial group as active and exclusively visible on the map."""
        dock = self._dock()
        group = dock._trial_group(trial_name)
        if group is None:
            raise KeyError(f"Trial '{trial_name}' not found.")
        dock._end_comparison()
        dock._active_trial = trial_name
        dock.set_exclusive_hypothesis_visibility(trial_name)
        return trial_name

    def delete_trial(self, trial_name):
        """Remove a trial group from the map without modal confirmation (JSON is kept)."""
        dock = self._dock()
        group = dock._trial_group(trial_name)
        if group is None:
            raise KeyError(f"Trial '{trial_name}' not found.")
        trial_groups.remove_trial(group)
        dock._forget_trials([trial_name])
        dock.sync_hypothesis_groups()
        return trial_name

    def load_trial_json(self, json_path, dem=None):
        """Load a saved trial JSON file, execute it on the DEM, and sync the UI."""
        dock = self._dock()
        dem_layer = self._resolve_dem(dem)
        trial_data = load_trial_json(json_path)
        group_name = dock._execute_structure_trial(dem_layer, trial_data, save_json=False)
        dock._apply_trial_data_to_ui(trial_data)
        return {"group_name": group_name, "mode": trial_data.get("mode")}

    def export_vector(self, output_dir, layers, driver="GeoJSON"):
        """Export the named vector layers (layer objects, IDs or names) to GeoJSON or FlatGeobuf."""
        if not layers:
            raise ValueError("Name the vector layers to export.")
        dock = self._dock()
        project = QgsProject.instance()
        selected = []
        for item in layers:
            layer = item if isinstance(item, QgsMapLayer) else project.mapLayer(item)
            if layer is None:
                found = project.mapLayersByName(str(item))
                layer = found[0] if found else None
            if layer is None:
                raise ValueError(f"Layer not found: {item}")
            selected.append(layer)
        return export_layers_to_vector(
            selected,
            output_dir,
            driver_name=driver,
            stratum_names=dock._stratum_names(selected),
        )

    def export_mbtiles(self, output_path, dem=None, extent=None, crs=None, min_zoom=None, max_zoom=None):
        """Export visible map layers to an offline MBTiles archive."""
        dock = self._dock()
        if extent is not None:
            rect = self._to_rect(extent)
            target_crs = QgsCoordinateReferenceSystem(crs) if crs else dock.iface.mapCanvas().mapSettings().destinationCrs()
        elif dem is not None or dock.dem_combo.currentLayer() is not None:
            dem_layer = self._resolve_dem(dem)
            rect = dem_layer.extent()
            target_crs = dem_layer.crs()
        else:
            canvas = dock.iface.mapCanvas()
            rect = canvas.extent()
            target_crs = canvas.mapSettings().destinationCrs()

        z_min = int(min_zoom) if min_zoom is not None else dock.ex_z_min.value()
        z_max = int(max_zoom) if max_zoom is not None else dock.ex_z_max.value()
        export_to_mbtiles(output_path, extent=rect, crs=target_crs, min_zoom=z_min, max_zoom=z_max)
        root = QgsProject.instance().layerTreeRoot()
        write_mbtiles_attribution(
            output_path,
            credits_of([n.layer() for n in root.findLayers() if n.isVisible() and n.layer()]),
        )
        return output_path
