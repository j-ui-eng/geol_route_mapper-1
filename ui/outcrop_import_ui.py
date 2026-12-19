# -*- coding: utf-8 -*-
"""Outcrop import: from point layers, selected features, GeoTrail and the clipboard."""

import os
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QMessageBox,
)
from qgis.core import (
    Qgis,
    QgsProject,
)
from ..core.attitude import (
    parts_from_rhr,
    CONVENTION_JAPANESE,
)
from ..core.geotrail_import import (
    check_schema,
    import_geotrail_package,
    is_geotrail,
    read_geotrail_outcrops,
)
from ..core.outcrop_import import (
    guess_fields,
    read_outcrops,
    sample_dem,
)
from ..core.utils import (
    ensure_projected_dem,
    log_error,
    notify_user,
)
from .common import (
    COORD_LATLON,
    FROM_DEM,
)


class OutcropImportMixin:
    """Methods of the dock that read outcrops into the Tab 2 table."""

    def _on_import_planar(self):
        layer = self.pl_import_layer.currentLayer()
        features = [] if layer is None else list(layer.selectedFeatures())
        if layer is not None and not features:
            features = list(layer.getFeatures())
        if len(features) > 1:
            features = self._choose_feature(layer, features)
            if not features:
                return
        if not features:
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "点のある点レイヤを選んでください。",
                level=Qgis.Warning,
            )
            return
        result = self._read_point_features(layer, features, self.pl_convention.currentData())
        if result is None:
            return
        outcrops, skipped, crs = result
        if not outcrops:
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"読み込めません: {skipped[0]}",
                level=Qgis.Warning,
            )
            return
        x, y, z, strike, dip = outcrops[0][:5]
        first, second = self._coord_texts(x, y, crs)
        if self._coord_mode == COORD_LATLON:
            self.pl_lat.setText(first)
            self.pl_lon.setText(second)
        else:
            self.pl_x0.setValue(float(first))
            self.pl_y0.setValue(float(second))
        self.pl_z0.setValue(z)
        self.pl_strike.setValue(strike)
        self.pl_dip.setValue(dip)
        self.pl_attitude.clear()
        angle, side, direction = parts_from_rhr(strike)
        notify_user(
            self.iface,
            "GeolRouteMapper",
            f"{layer.name()} の点を読み込みました: N{angle:.0f}{side} {dip:.0f}{direction}、"
            f"標高 {z:.1f} m",
            level=Qgis.Success,
        )

    def _on_import_outcrops(self):
        layer = self.cv_import_layer.currentLayer()
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return
        features = [] if layer is None else list(layer.selectedFeatures())
        if layer is not None and not features:
            features = list(layer.getFeatures())
        if not features:
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "点のある点レイヤを選んでください。",
                level=Qgis.Warning,
            )
            return

        result = self._read_point_features(
            layer, features, self.cv_convention.currentData()
        )
        if result is None:
            return
        outcrops, skipped, source_crs = result
        if outcrops and not self._confirm_import(outcrops, skipped, source_crs, self._import_fields):
            return

        for message in skipped:
            log_error("Skipped outcrop", message)
        if outcrops:
            self._fill_table(outcrops, source_crs)
        summary = f"{len(outcrops)} 点を読み込みました。"
        if skipped:
            summary += f" {len(skipped)} 点を除外（{skipped[0]}。詳細はログ）。"
        notify_user(
            self.iface,
            "GeolRouteMapper",
            summary,
            level=Qgis.Warning if skipped else Qgis.Success,
        )

    def _read_point_features(self, layer, features, convention):
        """``(outcrops, skipped, crs)`` from point features, or None if cancelled."""
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return None
        names = [f.name() for f in layer.fields()]
        if is_geotrail(names):
            return self._read_geotrail_features(layer, features, dem, names)
        fields = guess_fields(names)

        def ask(role, label):
            value, ok = QInputDialog.getItem(
                self, "フィールドの指定", f"{label}のフィールド:", names, 0, False
            )
            if ok:
                fields[role] = value
            return ok

        if not fields["elevation"]:
            value, ok = QInputDialog.getItem(
                self, "フィールドの指定", "標高のフィールド:", [FROM_DEM, *names], 0, False
            )
            if not ok:
                return None
            fields["elevation"] = None if value == FROM_DEM else value
        single = convention == CONVENTION_JAPANESE and fields["attitude"] and not fields["strike"]
        if not single:
            if not fields["strike"] and not ask("strike", "走向（日本式 1 列ならその列）"):
                return None
            if convention != CONVENTION_JAPANESE and not fields["dip"] and not ask("dip", "傾斜"):
                return None

        self._import_fields = fields
        try:
            target = ensure_projected_dem(dem, iface=self.iface).crs()
            outcrops, skipped = read_outcrops(
                layer,
                features,
                target,
                fields,
                convention,
                elevation_of=lambda x, y: sample_dem(dem, x, y, target),
            )
        except Exception as exc:
            log_error("Outcrop import failed", exc)
            notify_user(self.iface, "GeolRouteMapper", f"読込エラー: {exc}", level=Qgis.Critical)
            return None
        return outcrops, skipped, target

    def _on_import_geotrail_package(self):
        zip_path, _ = QFileDialog.getOpenFileName(
            self,
            "GeoTrail エクスポート ZIP を選択",
            self._trials_dir(),
            "GeoTrail ZIP (*.zip);;All Files (*)",
        )
        if not zip_path:
            return
        try:
            proj_dir = os.path.dirname(QgsProject.instance().fileName()) if QgsProject.instance().fileName() else ""
            extract_dir = None
            if proj_dir:
                stem = os.path.splitext(os.path.basename(zip_path))[0] or "geotrail"
                extract_dir = os.path.join(proj_dir, "geotrail_imports", stem)
            result = import_geotrail_package(zip_path, extract_dir=extract_dir)
            if result["structures_layer"] is not None:
                self.cv_import_layer.setLayer(result["structures_layer"])
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"グループ「{result['group_name']}」に {len(result['layers'])} レイヤを読み込みました。",
                level=Qgis.Success,
            )
        except Exception as exc:
            log_error("GeoTrail package import failed", exc)
            notify_user(self.iface, "GeolRouteMapper", f"GeoTrail ZIP 読込エラー: {exc}", level=Qgis.Critical)

    def _read_geotrail_features(self, layer, features, dem, names):
        """GeoTrail layers are read by the exchange rules, ignoring the notation choice."""
        self._import_fields = {"strike": "rhr_strike", "dip": "dip"}
        versions = (
            [f["schema_version"] for f in features] if "schema_version" in names else []
        )
        error, warnings = check_schema(names, versions)
        if error:
            notify_user(self.iface, "GeolRouteMapper", error, level=Qgis.Critical)
            return None
        if warnings:
            answer = QMessageBox.question(
                self, "GeoTrail の取り込み", "\n".join(warnings) + "\n\n続けて読み込みますか？"
            )
            if answer != QMessageBox.Yes:
                return None
        try:
            target = ensure_projected_dem(dem, iface=self.iface).crs()
            outcrops, skipped, overturned = read_geotrail_outcrops(
                layer,
                features,
                target,
                lambda x, y: sample_dem(dem, x, y, target),
            )
        except Exception as exc:
            log_error("GeoTrail import failed", exc)
            notify_user(self.iface, "GeolRouteMapper", f"読込エラー: {exc}", level=Qgis.Critical)
            return None
        if outcrops:
            # rhr_strike is already referred to true north.
            self.st_declination.setValue(0.0)
            message = "GeoTrail の真北基準の走向を使うため、磁気偏角を 0 にしました。"
            if overturned:
                message += f" 逆転層を {overturned} 点含みます。"
            notify_user(
                self.iface,
                "GeolRouteMapper",
                message,
                level=Qgis.Warning if overturned else Qgis.Info,
            )
        return outcrops, skipped, target
