# -*- coding: utf-8 -*-
"""DockWidget UI for GeolRouteMapper with 3 tabs, trial JSON persistence, and exclusive toggle."""

import os
import tempfile

from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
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
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapLayerProxyModel,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import QgsMapLayerComboBox, QgsMapToolEmitPoint

from ..core.basemap_generator import (
    LABEL_ALL,
    LABEL_INDEX,
    LABEL_NONE,
    LOCAL_ROAD_FILE_FILTER,
    create_basemap_groups,
    extract_streams,
    fetch_osm_roads,
    generate_contours,
    generate_hillshade,
)
from ..core.exporter import export_layers_to_vector, export_to_mbtiles
from ..core.structure_modeler import (
    create_curved_stratum_raster,
    create_dip_constrained_stratum_raster,
    create_planar_stratum_raster,
    default_trials_dir,
    extract_cross_section_profile,
    extract_stratum_contours_and_boundary,
    load_trial_json,
    register_hypothesis_group,
    save_trial_json,
)
from ..core.utils import ensure_projected_dem, log_error, notify_user
from .guide import DemGuideDialog
from .profile_dialog import ProfileDialog

PRIMARY_BUTTON_STYLE = (
    "QPushButton { background-color: #2E5E4E; color: #FFFFFF; border: none;"
    " border-radius: 4px; padding: 7px 14px; font-weight: 600; }"
    "QPushButton:hover { background-color: #3A7562; }"
    "QPushButton:pressed { background-color: #244B3E; }"
    "QPushButton:disabled { background-color: #9AA8A2; color: #E6ECE9; }"
)


def _style_primary(button):
    """Give a main-action button the accent style."""
    button.setStyleSheet(PRIMARY_BUTTON_STYLE)
    button.setCursor(Qt.PointingHandCursor)


class GeolRouteMapperDockWidget(QDockWidget):
    """Main DockWidget providing Basemap, Structure Modeling, and Export tabs."""

    TRIAL_GROUP_PREFIX = "Trial_"
    # Prefixes scanned for hypothesis groups; the Japanese one is from older projects.
    TRIAL_GROUP_PREFIXES = ("Trial_", "試行_")

    def __init__(self, iface, parent=None):
        super().__init__("GeolRouteMapper", parent)
        self.iface = iface
        self.setObjectName("GeolRouteMapperDockWidget")
        self._hypothesis_counter = 0
        self._trial_rasters = {}  # group name -> {dem, stratum, crs}
        self._section_tool = None
        self._section_points = []
        self._prev_map_tool = None

        self._build_ui()
        self._connect_layer_tree_sync()
        self.sync_hypothesis_groups()

    def _connect_layer_tree_sync(self):
        root = QgsProject.instance().layerTreeRoot()
        root.removedChildren.connect(self._on_layer_tree_changed)
        root.addedChildren.connect(self._on_layer_tree_changed)

    def _on_layer_tree_changed(self, *args):
        self.sync_hypothesis_groups()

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

        self.bm_guide_btn = QPushButton("使い方 / DEM の追加方法", tab)
        self.bm_guide_btn.setToolTip("DEM の入手から、QGIS への追加、生成までの手順を表示します。")
        self.bm_guide_btn.clicked.connect(self._show_dem_guide)
        form.addRow(self.bm_guide_btn)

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

        self.bm_label_mode = QComboBox(tab)
        self.bm_label_mode.addItem("計曲線のみ", LABEL_INDEX)
        self.bm_label_mode.addItem("全等高線", LABEL_ALL)
        self.bm_label_mode.addItem("表示しない", LABEL_NONE)
        self.bm_label_mode.setToolTip("等高線に標高の数字を一定間隔で表示します。")
        form.addRow("標高ラベル:", self.bm_label_mode)

        self.bm_stream_threshold = QSpinBox(tab)
        self.bm_stream_threshold.setRange(10, 100000)
        self.bm_stream_threshold.setValue(500)
        self.bm_stream_threshold.setSuffix(" cells")
        form.addRow("集水域閾値 (沢):", self.bm_stream_threshold)

        self.bm_stream_min_slope = QDoubleSpinBox(tab)
        self.bm_stream_min_slope.setRange(0.0, 30.0)
        self.bm_stream_min_slope.setDecimals(1)
        self.bm_stream_min_slope.setSingleStep(0.5)
        self.bm_stream_min_slope.setValue(2.0)
        self.bm_stream_min_slope.setSuffix(" °")
        self.bm_stream_min_slope.setToolTip(
            "この傾斜より緩い場所（平野部）の沢筋を除外します。0 で無効。"
        )
        form.addRow("平地除外の傾斜閾値 (沢):", self.bm_stream_min_slope)

        self.bm_add_hillshade = QCheckBox(
            "陰影起伏ラスタを追加（不透明度40%）", tab
        )
        self.bm_add_hillshade.setChecked(True)
        form.addRow(self.bm_add_hillshade)

        self.bm_fetch_roads = QCheckBox("Overpass API (OSM) から道路を取得する", tab)
        self.bm_fetch_roads.setChecked(True)
        form.addRow(self.bm_fetch_roads)

        self.bm_run_btn = QPushButton("ベースマップ2グループを生成", tab)
        _style_primary(self.bm_run_btn)
        self.bm_run_btn.clicked.connect(self._on_generate_basemap)
        form.addRow(self.bm_run_btn)

        return tab

    def _show_dem_guide(self):
        DemGuideDialog(self).exec_()

    def _notify_missing_dem(self):
        """Tell the user to pick a DEM, with a button that opens the guide."""
        bar = self.iface.messageBar() if self.iface is not None else None
        if bar is None:
            return
        item = bar.createMessage("GeolRouteMapper", "DEMレイヤを選択してください。")
        button = QPushButton("DEM の追加方法を見る")
        button.clicked.connect(self._show_dem_guide)
        item.layout().addWidget(button)
        bar.pushWidget(item, Qgis.Warning, 10)

    def _pick_local_road_file(self):
        settings = QSettings()
        last_dir = settings.value("GeolRouteMapper/last_road_dir", "")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "ローカル道路ベクタファイルを選択",
            last_dir or "",
            LOCAL_ROAD_FILE_FILTER,
        )
        if path:
            settings.setValue("GeolRouteMapper/last_road_dir", os.path.dirname(path))
        return path

    def _on_generate_basemap(self):
        dem = self.bm_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            proj_dem = ensure_projected_dem(dem, iface=self.iface)
            c_interval = self.bm_contour_interval.value()
            i_interval = self.bm_index_interval.value()
            label_mode = self.bm_label_mode.currentData()
            contours = generate_contours(
                proj_dem,
                interval=c_interval,
                index_interval=i_interval,
                label_mode=label_mode,
            )
            streams = extract_streams(
                proj_dem,
                threshold=self.bm_stream_threshold.value(),
                min_slope=self.bm_stream_min_slope.value(),
            )
            hillshade = (
                generate_hillshade(proj_dem, opacity=0.40)
                if self.bm_add_hillshade.isChecked()
                else None
            )
            roads = None
            if self.bm_fetch_roads.isChecked():
                roads = fetch_osm_roads(
                    proj_dem,
                    timeout=15,
                    iface=self.iface,
                    fallback_file_picker=self._pick_local_road_file,
                )
            create_basemap_groups(
                contours,
                stream_layer=streams,
                road_layer=roads,
                hillshade_layer=hillshade,
                index_interval=i_interval,
                label_mode=label_mode,
            )
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "ベースマップ（「等高線のみ」「沢・道入り」）を生成しました。"
                + ("" if roads is not None or not self.bm_fetch_roads.isChecked() else "（道路なし）"),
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
        finally:
            QApplication.restoreOverrideCursor()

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

        self.st_model_name = QLineEdit("Monoclinic", tab)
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

        action_row = QHBoxLayout()
        self.st_run_btn = QPushButton("地層等高線・境界線 (ΔZ=0) を作図", tab)
        _style_primary(self.st_run_btn)
        self.st_run_btn.clicked.connect(self._on_run_structure_model)
        self.st_load_json_btn = QPushButton("試行JSONから再読込・再描画", tab)
        self.st_load_json_btn.clicked.connect(self._on_load_trial_json)
        action_row.addWidget(self.st_run_btn)
        action_row.addWidget(self.st_load_json_btn)
        vbox.addLayout(action_row)

        # Hypothesis exclusive visibility list
        hyp_box = QGroupBox("仮説グループ排他的表示切替", tab)
        hyp_layout = QVBoxLayout(hyp_box)
        self.st_hyp_list = QListWidget(hyp_box)
        self.st_hyp_btn_group = QButtonGroup(self)
        self.st_hyp_btn_group.setExclusive(True)
        hyp_layout.addWidget(self.st_hyp_list)
        vbox.addWidget(hyp_box)
        vbox.addWidget(self._build_profile_box(tab))

        return tab

    def _build_profile_box(self, parent):
        box = QGroupBox("断面プロファイル（選択中の仮説）", parent)
        form = QFormLayout(box)

        def coord_spin():
            spin = QDoubleSpinBox(box)
            spin.setRange(-1.0e9, 1.0e9)
            spin.setDecimals(1)
            return spin

        self.pf_x1, self.pf_y1 = coord_spin(), coord_spin()
        self.pf_x2, self.pf_y2 = coord_spin(), coord_spin()
        start_row, end_row = QHBoxLayout(), QHBoxLayout()
        for label, spin in (("X", self.pf_x1), ("Y", self.pf_y1)):
            start_row.addWidget(QLabel(label, box))
            start_row.addWidget(spin)
        for label, spin in (("X", self.pf_x2), ("Y", self.pf_y2)):
            end_row.addWidget(QLabel(label, box))
            end_row.addWidget(spin)
        form.addRow("始点 (m):", start_row)
        form.addRow("終点 (m):", end_row)

        self.pf_samples = QSpinBox(box)
        self.pf_samples.setRange(10, 5000)
        self.pf_samples.setValue(200)
        self.pf_samples.setSuffix(" 点")
        form.addRow("サンプル数:", self.pf_samples)

        row = QHBoxLayout()
        self.pf_pick_btn = QPushButton("地図上で2点指定", box)
        self.pf_pick_btn.setToolTip("地図上で始点と終点を順にクリックします。")
        self.pf_pick_btn.clicked.connect(self._start_section_pick)
        self.pf_show_btn = QPushButton("断面を表示", box)
        _style_primary(self.pf_show_btn)
        self.pf_show_btn.clicked.connect(self._on_show_profile)
        row.addWidget(self.pf_pick_btn)
        row.addWidget(self.pf_show_btn)
        form.addRow(row)
        return box

    def _active_trial_group(self):
        """Name of the hypothesis group currently selected in the exclusive list."""
        for btn in self.st_hyp_btn_group.buttons():
            if btn.isChecked():
                return btn.text()
        return None

    def _start_section_pick(self):
        group = self._active_trial_group()
        record = self._trial_rasters.get(group) if group else None
        if record is None:
            self._notify_no_profile_source(group)
            return
        canvas = self.iface.mapCanvas()
        self._section_points = []
        self._prev_map_tool = canvas.mapTool()
        self._section_tool = QgsMapToolEmitPoint(canvas)
        self._section_tool.canvasClicked.connect(self._on_section_click)
        canvas.setMapTool(self._section_tool)
        notify_user(
            self.iface,
            "GeolRouteMapper",
            "地図上で断面の始点、終点の順にクリックしてください。",
            level=Qgis.Info,
            duration=6,
        )

    def _on_section_click(self, point, _button):
        group = self._active_trial_group()
        record = self._trial_rasters.get(group) if group else None
        canvas = self.iface.mapCanvas()
        if record is None:
            self._finish_section_pick()
            return
        dem_crs = QgsCoordinateReferenceSystem(record["crs"])
        xform = QgsCoordinateTransform(
            canvas.mapSettings().destinationCrs(), dem_crs, QgsProject.instance()
        )
        mapped = xform.transform(point)
        self._section_points.append(mapped)
        if len(self._section_points) == 1:
            self.pf_x1.setValue(mapped.x())
            self.pf_y1.setValue(mapped.y())
            return
        self.pf_x2.setValue(mapped.x())
        self.pf_y2.setValue(mapped.y())
        self._finish_section_pick()

    def _finish_section_pick(self):
        canvas = self.iface.mapCanvas()
        if self._section_tool is not None:
            try:
                self._section_tool.canvasClicked.disconnect(self._on_section_click)
            except TypeError:
                pass
            if self._prev_map_tool is not None:
                canvas.setMapTool(self._prev_map_tool)
            else:
                canvas.unsetMapTool(self._section_tool)
        self._section_tool = None
        self._section_points = []

    def _notify_no_profile_source(self, group):
        if group is None:
            message = "断面を作るには、先に「地層等高線・境界線」を作図してください。"
        else:
            message = (
                f"「{group}」はこのセッションで作図した仮説ではないため断面を作れません。"
                "試行JSONから再読込・再描画してください。"
            )
        notify_user(self.iface, "GeolRouteMapper", message, level=Qgis.Warning)

    def _on_show_profile(self):
        group = self._active_trial_group()
        record = self._trial_rasters.get(group) if group else None
        if record is None:
            self._notify_no_profile_source(group)
            return
        start = (self.pf_x1.value(), self.pf_y1.value())
        end = (self.pf_x2.value(), self.pf_y2.value())
        if start == end:
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "始点と終点が同じ位置です。測線を指定してください。",
                level=Qgis.Warning,
            )
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            profile = extract_cross_section_profile(
                record["dem"],
                record["stratum"],
                start,
                end,
                num_samples=self.pf_samples.value(),
            )
        except Exception as exc:
            log_error("Cross-section profile failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"断面プロファイルの作成に失敗しました: {exc}",
                level=Qgis.Critical,
            )
            return
        finally:
            QApplication.restoreOverrideCursor()
        ProfileDialog(
            profile, title=f"断面プロファイル: {group}", iface=self.iface, parent=self
        ).exec_()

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

        method_row = QHBoxLayout()
        method_row.addWidget(QLabel("補間手法:", page))
        self.cv_method_combo = QComboBox(page)
        self.cv_method_combo.addItems(
            [
                "dip_constrained (走向・傾斜制約付き加重最小二乗)",
                "thin_plate (RBF)",
                "multiquadric (RBF)",
                "cubic (RBF)",
                "linear (RBF)",
            ]
        )
        method_row.addWidget(self.cv_method_combo)
        vbox.addLayout(method_row)

        self.cv_table = QTableWidget(3, 5, page)
        self.cv_table.setHorizontalHeaderLabels(
            ["X", "Y", "Z (m)", "走向 (RHR°)", "傾斜 (°)"]
        )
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

    def _read_curved_rows(self, require_attitudes=False):
        """Read outcrop rows from cv_table, skipping completely blank rows.

        Raises ValueError with the 1-based row number on partial/invalid rows.
        """
        pts = []
        attitudes = []
        for r in range(self.cv_table.rowCount()):
            texts = []
            for c in range(5):
                item = self.cv_table.item(r, c)
                texts.append(item.text().strip() if item is not None else "")

            if all(t == "" for t in texts):
                continue

            if any(t == "" for t in texts[:3]):
                raise ValueError(
                    f"露頭テーブル {r + 1} 行目に未入力の座標 (X, Y, Z) があります。"
                )
            try:
                x, y, z = float(texts[0]), float(texts[1]), float(texts[2])
            except ValueError as exc:
                raise ValueError(
                    f"露頭テーブル {r + 1} 行目の座標が数値ではありません: {exc}"
                ) from exc
            pts.append((x, y, z))

            has_strike = texts[3] != ""
            has_dip = texts[4] != ""
            if require_attitudes or has_strike or has_dip:
                if not (has_strike and has_dip):
                    raise ValueError(
                        f"露頭テーブル {r + 1} 行目の走向または傾斜が片方のみ未入力です。"
                    )
                try:
                    strike = float(texts[3])
                    dip = float(texts[4])
                except ValueError as exc:
                    raise ValueError(
                        f"露頭テーブル {r + 1} 行目の走向・傾斜が数値ではありません: {exc}"
                    ) from exc
                attitudes.append((x, y, z, strike, dip))

        return pts, attitudes

    def _execute_structure_trial(self, dem, trial_data, save_json=True):
        """Execute planar/curved modeling, register group, and optionally save JSON."""
        proj_dem = ensure_projected_dem(dem, iface=self.iface)
        self._hypothesis_counter += 1
        model_name = (trial_data.get("model_name") or "hypothesis").strip()
        group_name = f"{self.TRIAL_GROUP_PREFIX}{self._hypothesis_counter:02d}_{model_name}"

        work_dir = tempfile.mkdtemp(prefix="geol_hyp_")
        stratum_path = os.path.join(work_dir, f"{group_name}_stratum.tif")
        mode = trial_data["mode"]

        if mode == "planar":
            p = trial_data["params"]
            create_planar_stratum_raster(
                proj_dem.source(),
                stratum_path,
                x0=p["x0"],
                y0=p["y0"],
                z0=p["z0"],
                strike_deg=p["strike_deg"],
                dip_deg=p["dip_deg"],
            )
        else:
            p = trial_data["params"]
            method = p.get("interpolation", "thin_plate")
            if method == "dip_constrained":
                create_dip_constrained_stratum_raster(
                    proj_dem.source(),
                    stratum_path,
                    outcrop_attitudes=p["outcrop_attitudes"],
                )
            else:
                create_curved_stratum_raster(
                    proj_dem.source(),
                    stratum_path,
                    control_points=p["control_points"],
                    rbf_function=method,
                )

        self._trial_rasters[group_name] = {
            "dem": proj_dem.source(),
            "stratum": stratum_path,
            "crs": proj_dem.crs().authid(),
        }

        res = extract_stratum_contours_and_boundary(
            proj_dem.source(),
            stratum_path,
            output_dir=work_dir,
            contour_interval=trial_data.get("contour_interval", 10.0),
            model_name=group_name,
        )
        register_hypothesis_group(
            group_name,
            res["stratum_contours_layer"],
            res["boundary_layer"],
        )
        self.sync_hypothesis_groups(active_group_name=group_name)

        if save_json:
            payload = dict(trial_data)
            payload["group_name"] = group_name
            payload["dem_source"] = dem.source()
            save_trial_json(
                payload,
                trials_dir=default_trials_dir(),
                trial_index=self._hypothesis_counter,
            )

        return group_name

    def _on_run_structure_model(self):
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            model_name = self.st_model_name.text().strip() or "hypothesis"
            c_interval = self.st_contour_interval.value()
            if self.st_radio_planar.isChecked():
                trial_data = {
                    "model_name": model_name,
                    "mode": "planar",
                    "contour_interval": c_interval,
                    "params": {
                        "x0": self.pl_x0.value(),
                        "y0": self.pl_y0.value(),
                        "z0": self.pl_z0.value(),
                        "strike_deg": self.pl_strike.value(),
                        "dip_deg": self.pl_dip.value(),
                    },
                    "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
                }
            else:
                method_key = self.cv_method_combo.currentText().split(" ", 1)[0]
                pts, attitudes = self._read_curved_rows(
                    require_attitudes=(method_key == "dip_constrained")
                )
                trial_data = {
                    "model_name": model_name,
                    "mode": "curved",
                    "contour_interval": c_interval,
                    "params": {
                        "interpolation": method_key,
                        "control_points": [list(pt) for pt in pts],
                        "outcrop_attitudes": [list(att) for att in attitudes],
                    },
                    "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
                }

            group_name = self._execute_structure_trial(dem, trial_data, save_json=True)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"仮説グループ「{group_name}」を作成・保存しました。",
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
        finally:
            QApplication.restoreOverrideCursor()

    def _on_load_trial_json(self):
        json_path, _ = QFileDialog.getOpenFileName(
            self,
            "試行パラメータJSONを選択",
            default_trials_dir(),
            "JSON Files (*.json);;All Files (*)",
        )
        if not json_path:
            return
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            notify_user(self.iface, "GeolRouteMapper", "再描画先のDEMレイヤを選択してください。")
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            trial_data = load_trial_json(json_path)
            self._apply_trial_data_to_ui(trial_data)
            group_name = self._execute_structure_trial(dem, trial_data, save_json=False)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"試行JSONから「{group_name}」を再描画しました。",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("Failed to reload trial JSON", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"試行JSON読込エラー: {exc}",
                level=Qgis.Critical,
            )
        finally:
            QApplication.restoreOverrideCursor()

    def _apply_trial_data_to_ui(self, trial_data):
        self.st_model_name.setText(str(trial_data.get("model_name", "hypothesis")))
        self.st_contour_interval.setValue(float(trial_data.get("contour_interval", 10.0)))
        p = trial_data.get("params", {})
        if trial_data.get("mode") == "planar":
            self.st_radio_planar.setChecked(True)
            self.pl_x0.setValue(float(p.get("x0", 0.0)))
            self.pl_y0.setValue(float(p.get("y0", 0.0)))
            self.pl_z0.setValue(float(p.get("z0", 0.0)))
            self.pl_strike.setValue(float(p.get("strike_deg", 0.0)))
            self.pl_dip.setValue(float(p.get("dip_deg", 30.0)))
        else:
            self.st_radio_curved.setChecked(True)
            interp = p.get("interpolation", "thin_plate")
            for idx in range(self.cv_method_combo.count()):
                if self.cv_method_combo.itemText(idx).startswith(interp):
                    self.cv_method_combo.setCurrentIndex(idx)
                    break
            rows = p.get("outcrop_attitudes") or p.get("control_points") or []
            self.cv_table.setRowCount(max(3, len(rows)))
            self.cv_table.clearContents()
            for r_idx, row_vals in enumerate(rows):
                for c_idx, val in enumerate(row_vals[:5]):
                    self.cv_table.setItem(r_idx, c_idx, QTableWidgetItem(str(val)))

    def sync_hypothesis_groups(self, active_group_name=None):
        """Dynamically scan layerTreeRoot for Trial_* groups and sync radio list."""
        root = QgsProject.instance().layerTreeRoot()
        found_groups = [
            child.name()
            for child in root.children()
            if hasattr(child, "findLayers")
            and child.name().startswith(self.TRIAL_GROUP_PREFIXES)
        ]

        if active_group_name is None:
            for name in found_groups:
                grp = root.findGroup(name)
                if grp is not None and grp.isVisible():
                    active_group_name = name
                    break
            if active_group_name is None and found_groups:
                active_group_name = found_groups[-1]

        for btn in list(self.st_hyp_btn_group.buttons()):
            self.st_hyp_btn_group.removeButton(btn)
            btn.deleteLater()
        self.st_hyp_list.clear()

        for name in found_groups:
            item = QListWidgetItem(self.st_hyp_list)
            radio = QRadioButton(name, self.st_hyp_list)
            radio.setChecked(name == active_group_name)
            radio.toggled.connect(
                lambda checked, gname=name: self.set_exclusive_hypothesis_visibility(
                    gname
                )
                if checked
                else None
            )
            self.st_hyp_btn_group.addButton(radio)
            self.st_hyp_list.addItem(item)
            self.st_hyp_list.setItemWidget(item, radio)

        if active_group_name is not None:
            self.set_exclusive_hypothesis_visibility(active_group_name)

    def set_exclusive_hypothesis_visibility(self, active_group_name):
        """Show only the selected Trial_* group and hide all other Trial_* groups."""
        root = QgsProject.instance().layerTreeRoot()
        for child in root.children():
            if hasattr(child, "findLayers") and child.name().startswith(
                self.TRIAL_GROUP_PREFIXES
            ):
                child.setItemVisibilityChecked(child.name() == active_group_name)

    # ------------------------------------------------------------------
    # Tab 3: Mobile App Export (GeoJSON / FlatGeobuf & MBTiles)
    # ------------------------------------------------------------------
    def _build_export_tab(self):
        tab = QWidget()
        vbox = QVBoxLayout(tab)

        # Vector batch export
        gj_box = QGroupBox("ベクタ一括出力 (EPSG:4326 / UTF-8 / スタイル属性付与)", tab)
        gj_layout = QVBoxLayout(gj_box)

        fmt_row = QHBoxLayout()
        fmt_row.addWidget(QLabel("出力形式:", gj_box))
        self.ex_vector_format = QComboBox(gj_box)
        self.ex_vector_format.addItems(["GeoJSON", "FlatGeobuf"])
        fmt_row.addWidget(self.ex_vector_format)
        gj_layout.addLayout(fmt_row)

        dir_row = QHBoxLayout()
        self.ex_geojson_dir = QLineEdit(gj_box)
        self.ex_geojson_dir.setPlaceholderText("出力先フォルダを選択...")
        dir_btn = QPushButton("参照...", gj_box)
        dir_btn.clicked.connect(self._browse_geojson_dir)
        dir_row.addWidget(self.ex_geojson_dir)
        dir_row.addWidget(dir_btn)
        gj_layout.addLayout(dir_row)

        self.ex_geojson_btn = QPushButton("表示中の全ベクタレイヤを出力", gj_box)
        _style_primary(self.ex_geojson_btn)
        self.ex_geojson_btn.clicked.connect(self._on_export_vector)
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
        _style_primary(self.ex_mbtiles_btn)
        self.ex_mbtiles_btn.clicked.connect(self._on_export_mbtiles)
        mb_form.addRow(self.ex_mbtiles_btn)

        vbox.addWidget(mb_box)
        vbox.addStretch(1)
        return tab

    def _browse_geojson_dir(self):
        d = QFileDialog.getExistingDirectory(self, "ベクタ出力先フォルダを選択")
        if d:
            self.ex_geojson_dir.setText(d)

    def _browse_mbtiles_path(self):
        p, _ = QFileDialog.getSaveFileName(
            self, "MBTiles保存先を指定", "", "MBTiles (*.mbtiles)"
        )
        if p:
            self.ex_mbtiles_path.setText(p)

    def _on_export_vector(self):
        out_dir = self.ex_geojson_dir.text().strip()
        if not out_dir:
            notify_user(self.iface, "GeolRouteMapper", "出力先フォルダを指定してください。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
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
            driver = self.ex_vector_format.currentText()
            paths = export_layers_to_vector(
                visible_vectors,
                out_dir,
                driver_name=driver,
                stratum_name=self.st_model_name.text().strip() or None,
            )
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"{len(paths)} 件の {driver} を出力しました。",
                level=Qgis.Success,
                duration=5,
            )
        except Exception as exc:
            log_error("Vector export failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"ベクタ出力エラー: {exc}",
                level=Qgis.Critical,
            )
        finally:
            QApplication.restoreOverrideCursor()

    def _on_export_mbtiles(self):
        out_path = self.ex_mbtiles_path.text().strip()
        if not out_path:
            notify_user(self.iface, "GeolRouteMapper", "MBTiles出力先を指定してください。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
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
        finally:
            QApplication.restoreOverrideCursor()
