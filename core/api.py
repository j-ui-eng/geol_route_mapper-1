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
from .alpha_overlay import OVERLAY_ALPHAS
from .exporter import export_layers_to_vector, export_to_mbtiles
from .persistence import outputs_dir
from .profile_plot import write_profile_csv
from .review import save_review as _save_review
from .road_credit import credits_of, write_mbtiles_attribution
from .structure_modeler import default_trials_dir, extract_path_profile, load_trial_json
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
        models = {
            model: [group.name() for group in groups]
            for model, groups in trial_groups.list_trials(root).items()
        }
        return {"active_trial": dock._active_trial, "models": models}

    def get_state(self):
        """Return current GeolRouteMapper panel state, available DEMs, and trials."""
        dock = self._dock()
        state = dock._review_state()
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
            "list_trials()": "List Model_* groups, Trial_* names, and active_trial",
            "select_trial(trial_name)": "Exclusively show a trial group on the map",
            "delete_trial(trial_name)": "Remove a trial group from the map (keeps JSON)",
            "load_trial_json(json_path, dem=None)": "Load and redraw a saved trial JSON",
            "extract_profile(x1, y1, x2, y2, ...)": "Extract cross-section profile and optionally save CSV",
            "export_vector(output_dir, driver='GeoJSON')": "Export visible vector layers to GeoJSON or FlatGeobuf",
            "export_mbtiles(output_path, ...)": "Export visible layers to offline MBTiles",
            "save_review(comment='')": "Save a review record snapshot under <project>_geol/review/",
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
        elev_min=None,
        elev_max=None,
        intersections=None,
        extent=None,
        crs=None,
    ):
        if contour_interval is not None:
            dock.st_contour_interval.setValue(float(contour_interval))
        if declination_west_deg is not None:
            dock.st_declination.setValue(float(declination_west_deg))
        if elev_min is not None:
            dock.rg_min_check.setChecked(True)
            dock.rg_min.setValue(float(elev_min))
        if elev_max is not None:
            dock.rg_max_check.setChecked(True)
            dock.rg_max.setValue(float(elev_max))
        if intersections is not None:
            dock.rg_points.setChecked(bool(intersections))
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
        elev_min=None,
        elev_max=None,
        intersections=None,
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
            elev_min=elev_min,
            elev_max=elev_max,
            intersections=intersections,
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
        interpolation="thin_plate",
        control_points=None,
        outcrop_attitudes=None,
        contour_interval=None,
        alpha=None,
        rbf_sigma=None,
        overlay=False,
        declination_west_deg=None,
        elev_min=None,
        elev_max=None,
        intersections=None,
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
            elev_min=elev_min,
            elev_max=elev_max,
            intersections=intersections,
            extent=extent,
            crs=crs,
        )

        require_att = interpolation in (
            "dip_constrained",
            "two_point_hermite",
            "hermite_rbf",
            "busk_arc",
        )
        if control_points is None and outcrop_attitudes is None:
            pts, attitudes = dock._read_curved_rows(require_attitudes=require_att)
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
                "interpolation": interpolation,
                "control_points": pts,
                "outcrop_attitudes": attitudes,
                "alpha": float(alpha) if alpha is not None else dock.cv_alpha.value(),
                "rbf_sigma": float(rbf_sigma) if rbf_sigma is not None else dock.cv_sigma.value(),
                "regularization": 1.0e-8,
            },
            "alpha_overlay": list(OVERLAY_ALPHAS)
            if interpolation == "two_point_hermite" and overlay
            else [],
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
            "interpolation": interpolation,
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

    def extract_profile(
        self,
        x1,
        y1,
        x2,
        y2,
        trial_name=None,
        num_samples=200,
        crs=None,
        save_csv_path=None,
    ):
        """Extract terrain and stratum elevation profile along a section line."""
        dock = self._dock()
        group = trial_name or dock._active_trial_group()
        record = dock._profile_source(group)
        if record is None:
            raise ValueError(f"No stratum raster available for trial '{group}'.")

        p1 = QgsPointXY(float(x1), float(y1))
        p2 = QgsPointXY(float(x2), float(y2))
        if crs:
            src = QgsCoordinateReferenceSystem(crs)
            dst = QgsCoordinateReferenceSystem(record["crs"])
            if src.isValid() and dst.isValid() and src != dst:
                xform = QgsCoordinateTransform(src, dst, QgsProject.instance())
                p1 = xform.transform(p1)
                p2 = xform.transform(p2)

        vertices = [(p1.x(), p1.y()), (p2.x(), p2.y())]
        profile = extract_path_profile(record["dem"], record["stratum"], vertices, int(num_samples))
        if save_csv_path:
            write_profile_csv(save_csv_path, profile)
        return {
            "trial": group,
            "samples": len(profile.get("distance", [])),
            "crossings": profile.get("crossings", []),
            "csv_path": save_csv_path,
        }

    def export_vector(self, output_dir, driver="GeoJSON"):
        """Export visible vector layers to GeoJSON or FlatGeobuf."""
        dock = self._dock()
        visible = dock._export_layers()
        if not visible:
            raise ValueError("No visible vector layers to export.")
        paths = export_layers_to_vector(
            visible,
            output_dir,
            driver_name=driver,
            stratum_names=dock._stratum_names(visible),
        )
        return paths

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

    def save_review(self, comment=""):
        """Save a review snapshot (inputs, state, images) under <project>_geol/review/."""
        dock = self._dock()
        folder = _save_review(
            os.path.join(outputs_dir(default_trials_dir()), "review"),
            str(comment or dock.review_comment.text()),
            dock._review_state(),
            dock._review_images(),
        )
        return folder
