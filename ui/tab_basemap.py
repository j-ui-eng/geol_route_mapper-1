# -*- coding: utf-8 -*-
"""Tab 1: basemap generation."""

import os
from qgis.PyQt.QtCore import (
    QSettings,
    Qt,
)
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsProject,
    QgsRectangle,
)
from ..core.basemap_generator import (
    LABEL_ALL,
    LABEL_INDEX,
    LABEL_NONE,
    LOCAL_ROAD_FILE_FILTER,
    BasemapOptions,
    generate_basemap,
)
from ..core.dem import (
    FILL_DISTANCE_DEFAULT,
    FILL_DISTANCE_MAX,
    check_dem,
    fill_nodata,
)
from ..core.persistence import (
    outputs_dir,
    trials_dir,
)
from ..core.trials import default_trials_dir
from ..core.utils import (
    crs_text,
    ensure_projected_dem,
    log_error,
    notify_user,
)
from .guide import DemGuideDialog
from .common import _shrinkable


class BasemapTabMixin:
    # ------------------------------------------------------------------
    # Review record for on-device testing
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Tab 1: Basemap Generation
    # ------------------------------------------------------------------
    def _build_basemap_tab(self):
        tab = QWidget()
        vbox = QVBoxLayout(tab)
        vbox.setSpacing(8)

        # Step 1: Primary data & extent
        src_box = QGroupBox("1. 対象範囲・データ取得", tab)
        src_form = QFormLayout(src_box)
        self.bm_range = self._make_range("生成する範囲", self.bm_dem_combo, src_box)
        src_form.addRow(self.bm_range)

        self.bm_fill_nodata = QCheckBox("DEM の空白（NoData）を補間して埋める", src_box)
        self.bm_fill_nodata.setToolTip(
            "欠損セルを周囲の標高で補間します。内陸の小さな欠損向けです。\n"
            "海岸線やデータ外縁の NoData も、最大検索距離の分だけ埋まります（海が陸の値になる）。\n"
            "再投影の前に実行します。"
        )
        src_form.addRow(self.bm_fill_nodata)
        self.bm_fill_distance = QSpinBox(src_box)
        self.bm_fill_distance.setRange(1, FILL_DISTANCE_MAX)
        self.bm_fill_distance.setValue(FILL_DISTANCE_DEFAULT)
        self.bm_fill_distance.setSuffix(" 画素")
        self.bm_fill_distance.setToolTip("欠損の縁からこの距離までを埋めます。それより広い欠損は残ります。")
        self.bm_fill_distance.setEnabled(False)
        self.bm_fill_nodata.toggled.connect(self.bm_fill_distance.setEnabled)
        src_form.addRow("最大検索距離:", self.bm_fill_distance)

        self.bm_extract_streams = QCheckBox("沢を抽出する", src_box)
        self.bm_extract_streams.setChecked(True)
        self.bm_extract_streams.setToolTip("時間のかかる工程です。不要なときは外すと速くなります。")
        src_form.addRow(self.bm_extract_streams)

        self.bm_fetch_roads = QCheckBox("道路を取得する", src_box)
        self.bm_fetch_roads.setChecked(True)
        src_form.addRow(self.bm_fetch_roads)

        self.bm_road_source = QComboBox(src_box)
        self.bm_road_source.addItem("地理院（失敗時と国外は OSM）", "gsi")
        self.bm_road_source.addItem("OSM（失敗時は地理院）", "osm")
        _shrinkable(self.bm_road_source)
        self.bm_fetch_roads.toggled.connect(self.bm_road_source.setEnabled)
        src_form.addRow("道路の取得元:", self.bm_road_source)
        vbox.addWidget(src_box)

        # Step 2: Analysis & rendering parameters
        param_box = QGroupBox("2. 抽出・描画設定", tab)
        param_form = QFormLayout(param_box)

        self.bm_contour_interval = QDoubleSpinBox(param_box)
        self.bm_contour_interval.setRange(1.0, 500.0)
        self.bm_contour_interval.setValue(10.0)
        self.bm_contour_interval.setSuffix(" m")
        param_form.addRow("主曲線間隔:", self.bm_contour_interval)

        self.bm_index_interval = QDoubleSpinBox(param_box)
        self.bm_index_interval.setRange(5.0, 1000.0)
        self.bm_index_interval.setValue(50.0)
        self.bm_index_interval.setSuffix(" m")
        param_form.addRow("計曲線間隔:", self.bm_index_interval)

        self.bm_label_mode = QComboBox(param_box)
        self.bm_label_mode.addItem("計曲線のみ", LABEL_INDEX)
        self.bm_label_mode.addItem("全等高線", LABEL_ALL)
        self.bm_label_mode.addItem("表示しない", LABEL_NONE)
        self.bm_label_mode.setToolTip("等高線に標高の数字を一定間隔で表示します。")
        param_form.addRow("標高ラベル:", self.bm_label_mode)

        self.bm_stream_threshold = QDoubleSpinBox(param_box)
        self.bm_stream_threshold.setRange(0.1, 10000.0)
        self.bm_stream_threshold.setDecimals(1)
        self.bm_stream_threshold.setSingleStep(5.0)
        self.bm_stream_threshold.setValue(25.0)
        self.bm_stream_threshold.setSuffix(" ha")
        self.bm_stream_threshold.setToolTip(
            "この集水面積（1 ha = 10,000 m²）以上の谷を沢として抽出します。DEM の解像度からセル数へ自動換算します。"
        )
        param_form.addRow("集水面積閾値 (沢):", self.bm_stream_threshold)

        self.bm_stream_min_slope = QDoubleSpinBox(param_box)
        self.bm_stream_min_slope.setRange(0.0, 30.0)
        self.bm_stream_min_slope.setDecimals(1)
        self.bm_stream_min_slope.setSingleStep(0.5)
        self.bm_stream_min_slope.setValue(2.0)
        self.bm_stream_min_slope.setSuffix(" °")
        self.bm_stream_min_slope.setToolTip(
            "この傾斜より緩い場所（平野部）の沢筋を除外します。0 で無効。"
        )
        param_form.addRow("平地除外の傾斜閾値 (沢):", self.bm_stream_min_slope)
        for widget in (self.bm_stream_threshold, self.bm_stream_min_slope):
            self.bm_extract_streams.toggled.connect(widget.setEnabled)

        self.bm_add_hillshade = QCheckBox(
            "陰影起伏ラスタを追加（不透明度40%）", param_box
        )
        self.bm_add_hillshade.setChecked(False)
        param_form.addRow(self.bm_add_hillshade)

        vbox.addWidget(param_box)

        # Step 3: Next step shortcut
        next_box = QGroupBox("3. エクスポート", tab)
        next_layout = QVBoxLayout(next_box)
        self.bm_to_export_btn = QPushButton("出力タブへ移動", next_box)
        self.bm_to_export_btn.setToolTip("調査前の最短出力として、タブ 3 の出力セクションへ移動します。")
        self.bm_to_export_btn.clicked.connect(self._go_to_export_tab)
        next_layout.addWidget(self.bm_to_export_btn)
        self.bm_guide_btn = QPushButton("DEM の追加手順", tab)
        self.bm_guide_btn.setToolTip("DEM の入手から、QGIS への追加、生成までの手順を表示します。")
        self.bm_guide_btn.clicked.connect(self._show_dem_guide)
        next_layout.addWidget(self.bm_guide_btn)
        vbox.addWidget(next_box)
        vbox.addStretch(1)

        return tab

    def _go_to_export_tab(self):
        """Switch to Tab 3 and focus the export section."""
        self.tabs.setCurrentIndex(2)
        self.ex_geojson_btn.setFocus()

    def _remember_basemap_extent(self, proj_dem):
        rect = proj_dem.extent()
        QgsProject.instance().writeEntry(
            "geol_route_mapper",
            "basemap_extent",
            f"{rect.xMinimum()},{rect.yMinimum()},{rect.xMaximum()},{rect.yMaximum()},"
            f"{crs_text(proj_dem.crs())}",
        )

    def _use_basemap_extent(self, selector):
        stored, found = QgsProject.instance().readEntry(
            "geol_route_mapper", "basemap_extent", ""
        )
        if not (found and stored):
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "このプロジェクトでは、まだベースマップを生成していません。",
                level=Qgis.Warning,
            )
            return
        *corners, authid = stored.split(",", 4)  # a WKT has commas
        selector.set_extent((QgsRectangle(*map(float, corners)), authid))

    def _show_dem_guide(self):
        DemGuideDialog(self).exec_()

    def _dem_usable(self, dem):
        """False (after telling the user what to do) when the DEM is broken or missing."""
        try:
            check_dem(dem)
        except ValueError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
            return False
        return True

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

    def _trials_dir(self):
        return trials_dir(default_trials_dir())

    def _unsaved_note(self):
        if QgsProject.instance().fileName():
            return ""
        return "（プロジェクト未保存のため、結果はプラグインの保存フォルダに置きました）"

    def _project_dir(self):
        """Start folder for export dialogs."""
        return os.path.dirname(QgsProject.instance().fileName())

    def _on_generate_basemap(self):
        dem = self.bm_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return
        if not self._dem_usable(dem):
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            folder = outputs_dir(default_trials_dir())
            os.makedirs(folder, exist_ok=True)
            if self.bm_fill_nodata.isChecked():
                dem = fill_nodata(
                    dem, self.bm_fill_distance.value(), output_dir=folder, iface=self.iface
                )
                if dem.name().endswith("_filled"):
                    QgsProject.instance().addMapLayer(dem)
                    self.bm_dem_combo.setLayer(dem)
            proj_dem = ensure_projected_dem(dem, iface=self.iface)
            if self.bm_range.extent is not None:
                proj_dem = self._clip_layer(proj_dem, self.bm_range.extent)
            options = BasemapOptions(
                contour_interval=self.bm_contour_interval.value(),
                index_interval=self.bm_index_interval.value(),
                label_mode=self.bm_label_mode.currentData(),
                extract_streams=self.bm_extract_streams.isChecked(),
                stream_area_ha=self.bm_stream_threshold.value(),
                stream_min_slope=self.bm_stream_min_slope.value(),
                hillshade=self.bm_add_hillshade.isChecked(),
                fetch_roads=self.bm_fetch_roads.isChecked(),
                prefer_gsi=self.bm_road_source.currentData() == "gsi",
            )
            result = generate_basemap(
                proj_dem, options, folder, self.iface, self._pick_local_road_file
            )
            self._remember_basemap_extent(proj_dem)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "ベースマップを生成しました。"
                + result.stream_error
                + ("（道路なし）" if result.roads_missing else "")
                + f"（{result.timing}）"
                + self._unsaved_note(),
                level=Qgis.Warning if result.stream_error else Qgis.Success,
                duration=10,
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
