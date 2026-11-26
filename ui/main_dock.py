# -*- coding: utf-8 -*-
"""DockWidget UI for GeolRouteMapper with 3 tabs and exclusive hypothesis toggle."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsMapLayerProxyModel,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import QgsMapLayerComboBox

from ..core.basemap_generator import (
    create_basemap_groups,
    extract_streams,
    fetch_osm_roads,
    generate_contours,
)
from ..core.exporter import export_layers_to_geojson, export_to_mbtiles
from ..core.structure_modeler import (
    create_curved_stratum_raster,
    create_planar_stratum_raster,
    extract_stratum_contours_and_boundary,
    register_hypothesis_group,
)
from ..core.utils import ensure_projected_dem, log_error, notify_user


class GeolRouteMapperDockWidget(QDockWidget):
    """Main DockWidget providing Basemap, Structure Modeling, and Export tabs."""

    def __init__(self, iface, parent=None):
        super().__init__("GeolRouteMapper", parent)
        self.iface = iface
        self.setObjectName("GeolRouteMapperDockWidget")
        self._hypothesis_counter = 0
        self._hypothesis_groups = []  # list of group names

        self._build_ui()

    def _build_ui(self):
        container = QWidget(self)
        layout = QVBoxLayout(container)
        self.tabs = QTabWidget(container)

        self.tabs.addTab(self._build_basemap_tab(), "1. ベースマップ生成")
        self.tabs.addTab(self._build_structure_tab(), "2. 地層等高線・境界線試行")
        self.tabs.addTab(self._build_export_tab(), "3. アプリ出力")

        layout.addWidget(self.tabs)
        self.setWidget(container)

    # ------------------------------------------------------------------
    # Tab 1: Basemap Generation
    # ------------------------------------------------------------------
    def _build_basemap_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)

        self.bm_dem_combo = QgsMapLayerComboBox(tab)
        self.bm_dem_combo.setFilters(QgsMapLayerProxyModel.RasterLayer)
        form.addRow("入力DEM:", self.bm_dem_combo)

        self.bm_contour_interval = QDoubleSpinBox(tab)
        self.bm_contour_interval.setRange(1.0, 500.0)
        self.bm_contour_interval.setValue(10.0)
        self.bm_contour_interval.setSuffix(" m")
        form.addRow("主曲線間隔:", self.bm_contour_interval)

        self.bm_index_interval = QDoubleSpinBox(tab)
        self.bm_index_interval.setRange(5.0, 1000.0)
        self.bm_index_interval.setValue(50.0)
        self.bm_index_interval.setSuffix(" m")
        form.addRow("計曲線間隔:", self.bm_index_interval)

        self.bm_stream_threshold = QSpinBox(tab)
        self.bm_stream_threshold.setRange(10, 100000)
        self.bm_stream_threshold.setValue(500)
        self.bm_stream_threshold.setSuffix(" cells")
        form.addRow("集水域閾値 (沢):", self.bm_stream_threshold)

        self.bm_fetch_roads = QCheckBox("Overpass API (OSM) から道路を取得する", tab)
        self.bm_fetch_roads.setChecked(True)
        form.addRow(self.bm_fetch_roads)

        self.bm_run_btn = QPushButton("ベースマップ2グループを生成", tab)
        self.bm_run_btn.clicked.connect(self._on_generate_basemap)
        form.addRow(self.bm_run_btn)

        return tab

    def _pick_local_road_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "ローカル道路ベクタファイルを選択",
            "",
            "Vector Files (*.geojson *.json *.gml *.gpkg);;All Files (*)",
        )
        return path

    def _on_generate_basemap(self):
        dem = self.bm_dem_combo.currentLayer()
        if dem is None:
            notify_user(self.iface, "GeolRouteMapper", "DEMレイヤを選択してください。")
            return
        try:
            proj_dem = ensure_projected_dem(dem, iface=self.iface)
            contours = generate_contours(
                proj_dem,
                interval=self.bm_contour_interval.value(),
                index_interval=self.bm_index_interval.value(),
            )
            streams = extract_streams(
                proj_dem, threshold=self.bm_stream_threshold.value()
            )
            roads = None
            if self.bm_fetch_roads.isChecked():
                roads = fetch_osm_roads(
                    proj_dem,
                    timeout=15,
                    iface=self.iface,
                    fallback_file_picker=self._pick_local_road_file,
                )
            create_basemap_groups(contours, stream_layer=streams, road_layer=roads)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "ベースマップ（「等高線のみ」「沢・道入り」）を生成しました。",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("Basemap generation failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"ベースマップ生成エラー: {exc}",
                level=Qgis.Critical,
            )

    # ------------------------------------------------------------------
    # Tab 2: Structure Modeling & Exclusive Hypothesis Comparison
    # ------------------------------------------------------------------
    def _build_structure_tab(self):
        tab = QWidget()
        vbox = QVBoxLayout(tab)

        top_form = QFormLayout()
        self.st_dem_combo = QgsMapLayerComboBox(tab)
        self.st_dem_combo.setFilters(QgsMapLayerProxyModel.RasterLayer)
        top_form.addRow("入力DEM:", self.st_dem_combo)

        self.st_model_name = QLineEdit("単斜仮説", tab)
        top_form.addRow("モデル名:", self.st_model_name)

        self.st_contour_interval = QDoubleSpinBox(tab)
        self.st_contour_interval.setRange(1.0, 500.0)
        self.st_contour_interval.setValue(10.0)
        self.st_contour_interval.setSuffix(" m")
        top_form.addRow("地層等高線間隔:", self.st_contour_interval)

        mode_row = QHBoxLayout()
        self.st_radio_planar = QRadioButton("平面モデル（単斜構造）", tab)
        self.st_radio_curved = QRadioButton("曲面モデル（褶曲・複数露頭）", tab)
        self.st_radio_planar.setChecked(True)
        mode_row.addWidget(self.st_radio_planar)
        mode_row.addWidget(self.st_radio_curved)
        top_form.addRow("構造モード:", mode_row)
        vbox.addLayout(top_form)

        # Stacked parameters for Planar vs Curved
        self.st_stack = QStackedWidget(tab)
        self.st_stack.addWidget(self._build_planar_page())
        self.st_stack.addWidget(self._build_curved_page())
        self.st_radio_planar.toggled.connect(
            lambda checked: self.st_stack.setCurrentIndex(0 if checked else 1)
        )
        vbox.addWidget(self.st_stack)

        self.st_run_btn = QPushButton("地層等高線・境界線 (ΔZ=0) を作図", tab)
        self.st_run_btn.clicked.connect(self._on_run_structure_model)
        vbox.addWidget(self.st_run_btn)

        # Hypothesis exclusive visibility list
        hyp_box = QGroupBox("仮説グループ排他的表示切替", tab)
        hyp_layout = QVBoxLayout(hyp_box)
        self.st_hyp_list = QListWidget(hyp_box)
        self.st_hyp_btn_group = QButtonGroup(self)
        self.st_hyp_btn_group.setExclusive(True)
        hyp_layout.addWidget(self.st_hyp_list)
        vbox.addWidget(hyp_box)

        return tab

    def _build_planar_page(self):
        page = QWidget()
        form = QFormLayout(page)

        self.pl_x0 = QDoubleSpinBox(page)
        self.pl_x0.setRange(-1e8, 1e8)
        self.pl_x0.setDecimals(2)
        form.addRow("基準露頭 X0:", self.pl_x0)

        self.pl_y0 = QDoubleSpinBox(page)
        self.pl_y0.setRange(-1e8, 1e8)
        self.pl_y0.setDecimals(2)
        form.addRow("基準露頭 Y0:", self.pl_y0)

        self.pl_z0 = QDoubleSpinBox(page)
        self.pl_z0.setRange(-1000.0, 9000.0)
        self.pl_z0.setDecimals(2)
        self.pl_z0.setSuffix(" m")
        form.addRow("基準露頭標高 Z0:", self.pl_z0)

        self.pl_strike = QDoubleSpinBox(page)
        self.pl_strike.setRange(0.0, 360.0)
        self.pl_strike.setDecimals(1)
        self.pl_strike.setSuffix(" °")
        form.addRow(
            "走向 (RHR: 傾斜方向を右手に見て北0°時計回り 0–360°):",
            self.pl_strike,
        )

        self.pl_dip = QDoubleSpinBox(page)
        self.pl_dip.setRange(0.0, 89.9)
        self.pl_dip.setDecimals(1)
        self.pl_dip.setValue(30.0)
        self.pl_dip.setSuffix(" °")
        form.addRow("傾斜角 (0–90°):", self.pl_dip)

        return page

    def _build_curved_page(self):
        page = QWidget()
        vbox = QVBoxLayout(page)

        rbf_row = QHBoxLayout()
        rbf_row.addWidget(QLabel("RBF補間関数:", page))
        self.cv_rbf_combo = QComboBox(page)
        self.cv_rbf_combo.addItems(["thin_plate", "multiquadric", "cubic", "linear"])
        rbf_row.addWidget(self.cv_rbf_combo)
        vbox.addLayout(rbf_row)

        self.cv_table = QTableWidget(3, 3, page)
        self.cv_table.setHorizontalHeaderLabels(["X", "Y", "Z (m)"])
        self.cv_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        vbox.addWidget(self.cv_table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("露頭点追加", page)
        add_btn.clicked.connect(lambda: self.cv_table.insertRow(self.cv_table.rowCount()))
        del_btn = QPushButton("選択行削除", page)
        del_btn.clicked.connect(self._remove_selected_table_row)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(del_btn)
        vbox.addLayout(btn_row)

        return page

    def _remove_selected_table_row(self):
        row = self.cv_table.currentRow()
        if row >= 0 and self.cv_table.rowCount() > 3:
            self.cv_table.removeRow(row)

    def _read_control_points(self):
        pts = []
        for r in range(self.cv_table.rowCount()):
            x_item = self.cv_table.item(r, 0)
            y_item = self.cv_table.item(r, 1)
            z_item = self.cv_table.item(r, 2)
            if x_item and y_item and z_item:
                pts.append(
                    (float(x_item.text()), float(y_item.text()), float(z_item.text()))
                )
        return pts

    def _on_run_structure_model(self):
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            notify_user(self.iface, "GeolRouteMapper", "DEMレイヤを選択してください。")
            return
        try:
            proj_dem = ensure_projected_dem(dem, iface=self.iface)
            self._hypothesis_counter += 1
            model_name = self.st_model_name.text().strip() or "仮説"
            group_name = f"試行_{self._hypothesis_counter:02d}_{model_name}"

            import tempfile

            work_dir = tempfile.mkdtemp(prefix="geol_hyp_")
            stratum_path = os.path.join(work_dir, f"{group_name}_stratum.tif")

            if self.st_radio_planar.isChecked():
                create_planar_stratum_raster(
                    proj_dem.source(),
                    stratum_path,
                    x0=self.pl_x0.value(),
                    y0=self.pl_y0.value(),
                    z0=self.pl_z0.value(),
                    strike_deg=self.pl_strike.value(),
                    dip_deg=self.pl_dip.value(),
                )
            else:
                pts = self._read_control_points()
                create_curved_stratum_raster(
                    proj_dem.source(),
                    stratum_path,
                    control_points=pts,
                    rbf_function=self.cv_rbf_combo.currentText(),
                )

            res = extract_stratum_contours_and_boundary(
                proj_dem.source(),
                stratum_path,
                output_dir=work_dir,
                contour_interval=self.st_contour_interval.value(),
                model_name=group_name,
            )
            register_hypothesis_group(
                group_name,
                res["stratum_contours_layer"],
                res["boundary_layer"],
            )
            self._add_hypothesis_radio(group_name)
            self.set_exclusive_hypothesis_visibility(group_name)

            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"仮説グループ「{group_name}」を作成しました。",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("Structure modeling failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"地層モデル作図エラー: {exc}",
                level=Qgis.Critical,
            )

    def _add_hypothesis_radio(self, group_name):
        if group_name not in self._hypothesis_groups:
            self._hypothesis_groups.append(group_name)
        item = QListWidgetItem(self.st_hyp_list)
        radio = QRadioButton(group_name, self.st_hyp_list)
        radio.setChecked(True)
        radio.toggled.connect(
            lambda checked, name=group_name: self.set_exclusive_hypothesis_visibility(name)
            if checked
            else None
        )
        self.st_hyp_btn_group.addButton(radio)
        self.st_hyp_list.addItem(item)
        self.st_hyp_list.setItemWidget(item, radio)

    def set_exclusive_hypothesis_visibility(self, active_group_name):
        """Show only the selected hypothesis group and hide all other 試行_* groups."""
        root = QgsProject.instance().layerTreeRoot()
        for name in self._hypothesis_groups:
            grp = root.findGroup(name)
            if grp is not None:
                grp.setItemVisibilityChecked(name == active_group_name)

    # ------------------------------------------------------------------
    # Tab 3: Mobile App Export (GeoJSON EPSG:4326 & MBTiles)
    # ------------------------------------------------------------------
    def _build_export_tab(self):
        tab = QWidget()
        vbox = QVBoxLayout(tab)

        # GeoJSON batch export
        gj_box = QGroupBox("GeoJSON 一括出力 (EPSG:4326 / UTF-8)", tab)
        gj_layout = QVBoxLayout(gj_box)

        dir_row = QHBoxLayout()
        self.ex_geojson_dir = QLineEdit(gj_box)
        self.ex_geojson_dir.setPlaceholderText("出力先フォルダを選択...")
        dir_btn = QPushButton("参照...", gj_box)
        dir_btn.clicked.connect(self._browse_geojson_dir)
        dir_row.addWidget(self.ex_geojson_dir)
        dir_row.addWidget(dir_btn)
        gj_layout.addLayout(dir_row)

        self.ex_geojson_btn = QPushButton("表示中の全ベクタレイヤをGeoJSON出力", gj_box)
        self.ex_geojson_btn.clicked.connect(self._on_export_geojson)
        gj_layout.addWidget(self.ex_geojson_btn)
        vbox.addWidget(gj_box)

        # MBTiles offline package export
        mb_box = QGroupBox("オフライン MBTiles 出力", tab)
        mb_form = QFormLayout(mb_box)

        self.ex_mb_dem_combo = QgsMapLayerComboBox(mb_box)
        self.ex_mb_dem_combo.setFilters(QgsMapLayerProxyModel.RasterLayer)
        mb_form.addRow("範囲基準DEM:", self.ex_mb_dem_combo)

        self.ex_z_min = QSpinBox(mb_box)
        self.ex_z_min.setRange(0, 22)
        self.ex_z_min.setValue(12)
        mb_form.addRow("最小ズーム (Z min):", self.ex_z_min)

        self.ex_z_max = QSpinBox(mb_box)
        self.ex_z_max.setRange(0, 22)
        self.ex_z_max.setValue(17)
        mb_form.addRow("最大ズーム (Z max):", self.ex_z_max)

        mb_file_row = QHBoxLayout()
        self.ex_mbtiles_path = QLineEdit(mb_box)
        self.ex_mbtiles_path.setPlaceholderText("出力 .mbtiles ファイルパス...")
        mb_btn = QPushButton("参照...", mb_box)
        mb_btn.clicked.connect(self._browse_mbtiles_path)
        mb_file_row.addWidget(self.ex_mbtiles_path)
        mb_file_row.addWidget(mb_btn)
        mb_form.addRow("出力先:", mb_file_row)

        self.ex_mbtiles_btn = QPushButton("表示中レイヤをMBTiles出力", mb_box)
        self.ex_mbtiles_btn.clicked.connect(self._on_export_mbtiles)
        mb_form.addRow(self.ex_mbtiles_btn)

        vbox.addWidget(mb_box)
        vbox.addStretch(1)
        return tab

    def _browse_geojson_dir(self):
        d = QFileDialog.getExistingDirectory(self, "GeoJSON出力先フォルダを選択")
        if d:
            self.ex_geojson_dir.setText(d)

    def _browse_mbtiles_path(self):
        p, _ = QFileDialog.getSaveFileName(
            self, "MBTiles保存先を指定", "", "MBTiles (*.mbtiles)"
        )
        if p:
            self.ex_mbtiles_path.setText(p)

    def _on_export_geojson(self):
        out_dir = self.ex_geojson_dir.text().strip()
        if not out_dir:
            notify_user(self.iface, "GeolRouteMapper", "出力先フォルダを指定してください。")
            return
        try:
            root = QgsProject.instance().layerTreeRoot()
            visible_vectors = [
                node.layer()
                for node in root.findLayers()
                if node.isVisible() and isinstance(node.layer(), QgsVectorLayer)
            ]
            if not visible_vectors:
                notify_user(
                    self.iface, "GeolRouteMapper", "表示中のベクタレイヤがありません。"
                )
                return
            paths = export_layers_to_geojson(visible_vectors, out_dir)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"{len(paths)} 件のGeoJSONを出力しました。",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("GeoJSON export failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"GeoJSON出力エラー: {exc}",
                level=Qgis.Critical,
            )

    def _on_export_mbtiles(self):
        out_path = self.ex_mbtiles_path.text().strip()
        if not out_path:
            notify_user(self.iface, "GeolRouteMapper", "MBTiles出力先を指定してください。")
            return
        try:
            dem = self.ex_mb_dem_combo.currentLayer()
            if dem is not None:
                extent = dem.extent()
                crs = dem.crs()
            else:
                canvas = self.iface.mapCanvas()
                extent = canvas.extent()
                crs = canvas.mapSettings().destinationCrs()

            export_to_mbtiles(
                out_path,
                extent=extent,
                crs=crs,
                min_zoom=self.ex_z_min.value(),
                max_zoom=self.ex_z_max.value(),
            )
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"MBTilesを出力しました: {out_path}",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("MBTiles export failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"MBTiles出力エラー: {exc}",
                level=Qgis.Critical,
            )
