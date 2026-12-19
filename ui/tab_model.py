# -*- coding: utf-8 -*-
"""Tab 2: structure modeling and trial comparison."""

import json
import math
import os
import shutil
import tempfile
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapLayerProxyModel,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)
from qgis.gui import (
    QgsCollapsibleGroupBox,
    QgsMapLayerComboBox,
    QgsMapToolEmitPoint,
)
from ..core import trial_groups
from ..core.attitude import (
    dip_direction_choices,
    parts_from_rhr,
    rhr_from_parts,
    CONVENTION_JAPANESE,
    CONVENTION_RHR,
    CONVENTION_SIGNED,
    parse_attitude,
    parse_japanese_attitude,
)
from ..core.azimuth import (
    azimuth_correction,
    corrected_params,
)
from ..core.coordinates import (
    parse_latlon,
    split_pair,
)
from ..core.geotrail_import import (
    check_schema,
    import_geotrail_package,
    is_geotrail,
    read_geotrail_outcrops,
)
from ..core.outcrop_import import (
    guess_fields,
    normalize_role,
    read_outcrops,
    sample_dem,
)
from ..core.outcrop_points import (
    create_outcrop_layer,
    trial_outcrops,
)
from ..core.persistence import (
    outputs_dir,
    persist_layers,
    safe_stem,
    trials_dir,
)
from ..core.models import get_model
from ..core.trial_crs import reproject_trial
from ..core.trials import (
    default_trials_dir,
    load_trial_json,
    next_trial_index,
    save_trial_json,
)
from ..core.structure_modeler import (
    clip_dem_to_extent,
    extract_stratum_contours_and_boundary,
    load_stratum_contour_layers,
    register_hypothesis_group,
)
from ..core.utils import (
    crs_text,
    ensure_projected_dem,
    working_crs,
    log_error,
    notify_user,
)
from .map_tools import RectangleTool
from .extra_tools import (
    LABEL_KEY,
    TRIAL_KEY,
    CancelledError,
    run_with_progress,
)
from .range_selector import RangeSelector
from .common import (
    _style_primary,
    COORD_LATLON,
    COORD_PROJECTED,
    WGS84,
    FROM_DEM,
    OUTCROPS_KEY,
    _shrinkable,
    _value_range,
    _table_rows,
    _is_float,
    _CurrentPageStack,
)


class ModelTabMixin:
    # ------------------------------------------------------------------
    # Tab 2: Structure Modeling & Exclusive Hypothesis Comparison
    # ------------------------------------------------------------------
    def _build_structure_tab(self):
        self.st_subtabs = QTabWidget()

        # Sub-tab 1: Input -> Method -> Output settings
        create_scroll = QScrollArea(self.st_subtabs)
        create_scroll.setWidgetResizable(True)
        tab = QWidget()
        vbox = QVBoxLayout(tab)
        vbox.setSpacing(8)

        # Step 1: Primary data input (coordinates, declination, outcrop data)
        data_box = QGroupBox("1. 露頭データ", tab)
        data_layout = QVBoxLayout(data_box)
        data_form = QFormLayout()

        self.st_coord_mode = QComboBox(data_box)
        self.st_coord_mode.addItem("緯度経度 (WGS84 / JGD2011)", COORD_LATLON)
        self.st_coord_mode.addItem("DEM の座標系 (X, Y: m)", COORD_PROJECTED)
        _shrinkable(self.st_coord_mode)
        data_form.addRow("座標の入力:", self.st_coord_mode)

        self.st_declination = QDoubleSpinBox(data_box)
        self.st_declination.setRange(-30.0, 30.0)
        self.st_declination.setDecimals(1)
        self.st_declination.setSingleStep(0.5)
        self.st_declination.setSuffix(" °")
        self.st_declination.setToolTip(
            "走向が磁北基準のとき、偏角を西偏を正で入力します（国土地理院の値）。\n"
            "クリノメーターで補正済みなら 0 にします。投影座標の真北とのずれは自動で補正します。"
        )
        data_form.addRow("磁気偏角 (西偏):", self.st_declination)
        self.st_coord_label = QLabel(data_box)
        self.st_coord_label.setWordWrap(True)
        data_form.addRow(self.st_coord_label)

        mode_row = QVBoxLayout()
        mode_row.setSpacing(4)
        self.st_radio_planar = QRadioButton("単一露頭・走向線（平面）", data_box)
        self.st_radio_curved = QRadioButton("複数露頭テーブル（曲面）", data_box)
        self.st_radio_planar.setChecked(True)
        mode_row.addWidget(self.st_radio_planar)
        mode_row.addWidget(self.st_radio_curved)
        data_form.addRow("入力形式:", mode_row)
        data_layout.addLayout(data_form)

        # Stacked primary data inputs for Planar vs Curved
        self.st_stack = _CurrentPageStack(data_box)
        # Never taller than the visible page; spare space goes below the tab.
        self.st_stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.st_stack.addWidget(self._build_planar_page())
        self.st_stack.addWidget(self._build_curved_page())
        data_layout.addWidget(self.st_stack)
        vbox.addWidget(data_box)

        # Step 2: Analysis method settings
        method_box = QGroupBox("2. 解析手法", tab)
        method_layout = QVBoxLayout(method_box)
        self.pl_method_note = QLabel(
            "単斜平面（または選択走向線）で解析", method_box
        )
        self.pl_method_note.setWordWrap(True)
        method_layout.addWidget(self.pl_method_note)
        self.cv_method_panel = self._build_curved_method_panel(method_box)
        method_layout.addWidget(self.cv_method_panel)
        vbox.addWidget(method_box)

        self.st_radio_planar.toggled.connect(
            lambda checked: self._show_model_page(0 if checked else 1)
        )
        self._show_model_page(0)

        # Step 3: Output settings
        vbox.addWidget(self._build_range_box(tab))
        vbox.addStretch(1)
        create_scroll.setWidget(tab)
        self.st_subtabs.addTab(create_scroll, "入力・作図")

        self._coord_mode = COORD_LATLON
        self.st_coord_mode.currentIndexChanged.connect(self._on_coord_mode_changed)
        self.st_dem_combo.layerChanged.connect(lambda *_: self._update_coord_widgets())
        self._update_coord_widgets()

        # Sub-tab 2: Post-run hypothesis comparison & cross-section
        review_scroll = QScrollArea(self.st_subtabs)
        review_scroll.setWidgetResizable(True)
        review_tab = QWidget()
        review_vbox = QVBoxLayout(review_tab)
        review_vbox.setSpacing(8)
        review_vbox.addWidget(self._build_hypothesis_box(review_tab))
        review_vbox.addStretch(1)
        review_scroll.setWidget(review_tab)
        self.st_subtabs.addTab(review_scroll, "仮説比較")

        return self.st_subtabs

    @staticmethod
    def _collapsible(title, parent):
        box = QgsCollapsibleGroupBox(title, parent)
        box.setSaveCollapsedState(False)
        return box

    def _build_hypothesis_box(self, parent):
        box = QGroupBox("仮説管理・比較", parent)
        layout = QVBoxLayout(box)
        self.st_hyp_tree = QTreeWidget(box)
        self.st_hyp_tree.setHeaderLabels(["試行", "内容"])
        self.st_hyp_tree.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.st_hyp_tree.setMinimumHeight(160)
        self.st_hyp_tree.setToolTip(
            "選んだ試行だけを地図に表示します。重ねて比べるには、Ctrl で複数選んで「重ねて表示」。"
        )
        self.st_hyp_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.st_hyp_tree.currentItemChanged.connect(self._on_hypothesis_selected)
        layout.addWidget(self.st_hyp_tree)

        actions = QHBoxLayout()
        for text, callback in (
            ("重ねて表示", self._on_compare_hypotheses),
            ("名前を付ける", self._on_label_hypothesis),
            ("入力欄に呼び出す", self._on_recall_hypothesis),
        ):
            button = QPushButton(text, box)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.st_compare_legend = QLabel(box)
        self.st_compare_legend.setWordWrap(True)
        layout.addWidget(self.st_compare_legend)

        row = QHBoxLayout()
        delete = QPushButton("選択を削除", box)
        delete.clicked.connect(self._on_delete_hypothesis)
        row.addWidget(delete)
        layout.addLayout(row)
        return box

    def _show_model_page(self, index):
        self.st_stack.setCurrentIndex(index)
        self.st_stack.updateGeometry()
        if hasattr(self, "pl_method_note"):
            self.pl_method_note.setVisible(index == 0)
        if hasattr(self, "cv_method_panel"):
            self.cv_method_panel.setVisible(index == 1)

    def _build_run_row(self, parent):
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 8, 0)
        row.setSpacing(8)
        self.st_run_btn = QPushButton("地層等高線・境界線を作図", parent)
        _style_primary(self.st_run_btn)
        self.st_run_btn.clicked.connect(self._on_run_structure_model)
        self.st_load_json_btn = QPushButton("JSON から再描画", parent)
        self.st_load_json_btn.clicked.connect(self._on_load_trial_json)
        row.addWidget(self.st_run_btn, 1)
        row.addWidget(self.st_load_json_btn)
        return row

    def _build_range_box(self, parent):
        outer = QGroupBox("3. 出力設定・範囲", parent)
        column = QVBoxLayout(outer)
        column.setContentsMargins(6, 6, 6, 6)

        out_form = QFormLayout()
        self.st_model_name = QComboBox(outer)
        self.st_model_name.setEditable(True)
        self.st_model_name.setInsertPolicy(QComboBox.NoInsert)
        self.st_model_name.addItems(trial_groups.MODEL_PRESETS)
        self.st_model_name.setToolTip(
            "仮説をまとめるグループ名（例: Monoclinic, Fold, FmA_Base）です。\n"
            "レイヤパネルの Model_<名前> フォルダ分けや仮説の整理に使います。"
        )
        out_form.addRow("モデル名 (グループ):", self.st_model_name)

        interval_row = QHBoxLayout()
        self.st_contour_interval = QDoubleSpinBox(outer)
        self.st_contour_interval.setRange(1.0, 500.0)
        self.st_contour_interval.setValue(10.0)
        self.st_contour_interval.setSuffix(" m")
        self.st_sync_interval_btn = QPushButton("ベースマップと同じ", outer)
        self.st_sync_interval_btn.setToolTip(
            "Tab 1 の主曲線間隔と同じ値に揃えます（地形等高線と地層境界の交点で一致します）。"
        )
        self.st_sync_interval_btn.clicked.connect(
            lambda: self.st_contour_interval.setValue(self.bm_contour_interval.value())
        )
        interval_row.addWidget(self.st_contour_interval, 1)
        interval_row.addWidget(self.st_sync_interval_btn)
        out_form.addRow("地層等高線間隔:", interval_row)
        column.addLayout(out_form)
        self.rg_range = self._make_range("計算する範囲", self.st_dem_combo, outer)
        self.rg_range.add_action(
            "ベースマップと同じ", lambda: self._use_basemap_extent(self.rg_range)
        )
        column.addWidget(self.rg_range)
        return outer

    def _make_range(self, title, dem_combo, parent):
        selector = RangeSelector(
            title,
            self.iface,
            lambda: self._projected_crs(dem_combo.currentLayer()),
            parent,
        )
        selector.pickRequested.connect(self._start_rect_pick)
        dem_combo.layerChanged.connect(lambda *_: selector.set_extent(selector.extent))
        return selector

    @property
    def _extent(self):
        """Modeling range: (QgsRectangle, crs authid) or None."""
        return self.rg_range.extent

    def _set_extent(self, extent):
        self.rg_range.set_extent(extent)

    def _clip_layer(self, proj_dem, extent):
        """Temporary DEM layer cut to ``(rect, authid)``."""
        rect, authid = extent
        rect = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(authid), proj_dem.crs(), QgsProject.instance()
        ).transformBoundingBox(rect)
        path = os.path.join(tempfile.mkdtemp(prefix="geol_clip_"), "dem_clip.tif")
        clip_dem_to_extent(
            proj_dem.source(),
            [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()],
            path,
        )
        layer = QgsRasterLayer(path, f"{proj_dem.name()}_clip")
        if not layer.isValid():
            raise RuntimeError("切り抜いた DEM を読み込めません。")
        return layer

    def _start_rect_pick(self, selector=None):
        self._finish_point_pick()
        self._finish_rect_pick()
        self._rect_target = selector or self.rg_range
        canvas = self.iface.mapCanvas()
        self._rect_prev_tool = canvas.mapTool()
        self._rect_tool = RectangleTool(canvas)
        self._rect_tool.selected.connect(self._on_rect_selected)
        self._rect_tool.cancelled.connect(self._finish_rect_pick)
        canvas.setMapTool(self._rect_tool)

    def _on_rect_selected(self, rect):
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self._rect_target.set_extent((QgsRectangle(rect), crs_text(crs)))
        self._finish_rect_pick()

    def _finish_rect_pick(self):
        tool, self._rect_tool = self._rect_tool, None
        if tool is None:
            return
        canvas = self.iface.mapCanvas()
        tool.clear()
        if canvas.mapTool() == tool:
            if self._rect_prev_tool is not None:
                canvas.setMapTool(self._rect_prev_tool)
            else:
                canvas.unsetMapTool(tool)

    def _active_trial_group(self):
        """Name of the hypothesis group currently shown."""
        return self._active_trial

    def _build_planar_page(self):
        page = QWidget()
        form = QFormLayout(page)
        form.addRow(self._build_planar_import(page))

        self.pl_strike_angle = QDoubleSpinBox(page)
        self.pl_strike_angle.setRange(0.0, 90.0)
        self.pl_strike_angle.setDecimals(1)
        self.pl_strike_angle.setPrefix("N ")
        self.pl_strike_angle.setSuffix(" °")
        self.pl_strike_side = QComboBox(page)
        self.pl_strike_side.addItems(["E", "W"])
        strike_row = QHBoxLayout()
        strike_row.addWidget(self.pl_strike_angle, 1)
        strike_row.addWidget(self.pl_strike_side)
        form.addRow("走向:", strike_row)
        self.pl_dip_dir = QComboBox(page)
        self.pl_dip_row = QHBoxLayout()
        form.addRow("傾斜:", self.pl_dip_row)

        self.pl_attitude = QLineEdit(page)
        self.pl_attitude.setPlaceholderText("例: N30E 50W（入力すると走向・傾斜に反映）")
        self.pl_attitude.editingFinished.connect(self._apply_planar_notation)
        form.addRow("まとめ入力:", self.pl_attitude)

        self.pl_lat = QLineEdit(page)
        self.pl_lat.setPlaceholderText("36.2381 / 36°14′17″（「緯度, 経度」の貼付可）")
        self.pl_lat.editingFinished.connect(self._split_planar_pair)
        self.pl_lat_label = QLabel("基準露頭 緯度:", page)
        form.addRow(self.pl_lat_label, self.pl_lat)
        self.pl_lon = QLineEdit(page)
        self.pl_lon.setPlaceholderText("137.9720 / 137°58′19″")
        self.pl_lon_label = QLabel("基準露頭 経度:", page)
        form.addRow(self.pl_lon_label, self.pl_lon)

        self.pl_x0 = QDoubleSpinBox(page)
        self.pl_x0.setRange(-1e8, 1e8)
        self.pl_x0.setDecimals(2)
        self.pl_x0_label = QLabel("基準露頭 X0 (m):", page)
        form.addRow(self.pl_x0_label, self.pl_x0)

        self.pl_y0 = QDoubleSpinBox(page)
        self.pl_y0.setRange(-1e8, 1e8)
        self.pl_y0.setDecimals(2)
        self.pl_y0_label = QLabel("基準露頭 Y0 (m):", page)
        form.addRow(self.pl_y0_label, self.pl_y0)

        self.pl_z0 = QDoubleSpinBox(page)
        self.pl_z0.setRange(-1000.0, 9000.0)
        self.pl_z0.setDecimals(2)
        self.pl_z0.setSuffix(" m")
        form.addRow("基準露頭標高 Z0:", self.pl_z0)

        pick = QPushButton("地図で指定", page)
        pick.setToolTip("クリックした位置と、DEM の標高を入力します。")
        pick.setProperty("kind", "pick")
        pick.clicked.connect(lambda: self._start_point_pick("planar"))
        form.addRow(pick)

        self.pl_strike = QDoubleSpinBox(page)
        self.pl_strike.setRange(0.0, 360.0)
        self.pl_strike.setDecimals(1)
        self.pl_strike.setSuffix(" °")
        self.pl_strike.setToolTip(
            "右手の法則 (RHR): 傾斜方向を右手に見て、北から時計回りに 0–360°。"
        )
        form.addRow("走向 (RHR):", self.pl_strike)

        self.pl_dip = QDoubleSpinBox(page)
        self.pl_dip.setRange(0.0, 89.9)
        self.pl_dip.setDecimals(1)
        self.pl_dip.setValue(30.0)
        self.pl_dip.setSuffix(" °")
        self.pl_dip_row.addWidget(self.pl_dip, 1)
        self.pl_dip_row.addWidget(self.pl_dip_dir)
        self.pl_strike.valueChanged.connect(self._show_japanese_strike)
        self.pl_strike_angle.valueChanged.connect(self._apply_japanese_parts)
        self.pl_strike_side.currentIndexChanged.connect(self._apply_japanese_parts)
        self.pl_dip_dir.currentIndexChanged.connect(self._apply_japanese_parts)
        self._show_japanese_strike()


        return page

    def _build_curved_method_panel(self, parent):
        panel = QWidget(parent)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(0, 0, 0, 0)
        note = QLabel(
            "傾斜制約付き補間（dip_constrained）: 各露頭の走向・傾斜の平面を、"
            "距離の逆数で混ぜます。全露頭に走向・傾斜が必要です。",
            panel,
        )
        note.setWordWrap(True)
        vbox.addWidget(note)
        return panel

    def _build_curved_page(self):
        page = QWidget()
        vbox = QVBoxLayout(page)

        import_box = self._collapsible("点レイヤから読込", page)
        import_form = QFormLayout(import_box)
        self.cv_import_layer = QgsMapLayerComboBox(page)
        self.cv_import_layer.setFilters(QgsMapLayerProxyModel.PointLayer)
        import_form.addRow("点レイヤ:", self.cv_import_layer)
        self.cv_convention = QComboBox(page)
        self.cv_convention.addItem("RHR (走向 0–360, 傾斜 0–90)", CONVENTION_RHR)
        self.cv_convention.addItem("傾斜が符号付き (右側が正)", CONVENTION_SIGNED)
        self.cv_convention.addItem("日本式 (N30E / 50W)", CONVENTION_JAPANESE)
        _shrinkable(self.cv_convention)
        import_form.addRow("属性の表記:", self.cv_convention)
        import_btn = QPushButton("読み込む（選択がなければ全点）", page)
        import_btn.clicked.connect(self._on_import_outcrops)
        import_form.addRow(import_btn)
        self.cv_geotrail_zip_btn = QPushButton("GeoTrail (ZIP) をグループで読込", page)
        self.cv_geotrail_zip_btn.clicked.connect(self._on_import_geotrail_package)
        import_form.addRow(self.cv_geotrail_zip_btn)
        vbox.addWidget(import_box)

        self.cv_table = QTableWidget(3, 6, page)
        self.cv_table.setMinimumHeight(224)  # header and about six rows
        header = self.cv_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        for col in (5,):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        for r in range(self.cv_table.rowCount()):
            self._set_row_enabled(r, True)
        self.cv_table.itemChanged.connect(self._split_table_pair)
        vbox.addWidget(self.cv_table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("露頭点追加", page)
        add_btn.clicked.connect(self._add_table_row)
        del_btn = QPushButton("選択行削除", page)
        del_btn.clicked.connect(self._remove_selected_table_row)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(del_btn)
        clear_btn = QPushButton("全消去", page)
        clear_btn.clicked.connect(self._clear_table)
        btn_row.addWidget(clear_btn)
        vbox.addLayout(btn_row)

        pick_row = QHBoxLayout()
        self.cv_pick_btn = QPushButton("地図クリックで追加", page)
        self.cv_pick_btn.setCheckable(True)
        self.cv_pick_btn.setToolTip("クリックするたびに行を追加します。右クリックで終了します。")
        self.cv_pick_btn.clicked.connect(
            lambda checked: self._start_point_pick("table")
            if checked
            else self._finish_point_pick()
        )
        fill_z = QPushButton("空の標高を DEM から補完", page)
        fill_z.clicked.connect(self._fill_elevations)
        pick_row.addWidget(self.cv_pick_btn)
        pick_row.addWidget(fill_z)
        vbox.addLayout(pick_row)
        vbox.addWidget(self._build_row_attitude(page))

        hint = QLabel("走向は RHR の数値か N30E 50W で入力します。表計算ソフトから貼り付けできます。", page)
        hint.setWordWrap(True)
        vbox.addWidget(hint)


        return page

    # ------------------------------------------------------------------
    # Coordinate input (latitude/longitude or DEM CRS)
    # ------------------------------------------------------------------
    def _model_crs(self):
        """CRS the model is computed in."""
        return self._projected_crs(self.st_dem_combo.currentLayer())

    def _projected_crs(self, dem):
        """Projected CRS used for ``dem``, without reprojecting it."""
        if dem is None:
            return None
        return working_crs(dem)

    def _require_model_crs(self):
        crs = self._model_crs()
        if crs is None:
            raise ValueError("緯度経度を変換するため、入力DEMを選択してください。")
        return crs

    def _latlon_to_xy(self, lat, lon, crs):
        point = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(WGS84), crs, QgsProject.instance()
        ).transform(QgsPointXY(lon, lat))
        return point.x(), point.y()

    def _xy_to_latlon(self, x, y, crs):
        point = QgsCoordinateTransform(
            crs, QgsCoordinateReferenceSystem(WGS84), QgsProject.instance()
        ).transform(QgsPointXY(x, y))
        return point.y(), point.x()

    def _coord_texts(self, x, y, crs):
        """The two coordinate cells for a point given in ``crs``."""
        if self._coord_mode == COORD_LATLON:
            lat, lon = self._xy_to_latlon(x, y, crs)
            return f"{lat:.7f}", f"{lon:.7f}"
        target = self._model_crs()
        if target is not None and target != crs:
            point = QgsCoordinateTransform(crs, target, QgsProject.instance()).transform(
                QgsPointXY(x, y)
            )
            x, y = point.x(), point.y()
        return str(round(x, 3)), str(round(y, 3))

    def _update_coord_widgets(self):
        latlon = self._coord_mode == COORD_LATLON
        for widget in (self.pl_lat, self.pl_lat_label, self.pl_lon, self.pl_lon_label):
            widget.setVisible(latlon)
        for widget in (self.pl_x0, self.pl_x0_label, self.pl_y0, self.pl_y0_label):
            widget.setVisible(not latlon)
        names = ["緯度", "経度"] if latlon else ["X (m)", "Y (m)"]
        self.cv_table.setHorizontalHeaderLabels(
            names + ["Z (m)", "走向", "傾斜 (°)", "使用"]
        )
        crs = self._model_crs()
        if crs is None:
            text = "入力DEMを選ぶと、計算に使う座標系を表示します。"
        elif latlon:
            text = f"緯度経度は {crs.authid()} に変換して計算します。"
        else:
            text = f"X は東向き、Y は北向き（{crs.authid()}）。"
        self.st_coord_label.setText(text)

    def _cell(self, row, column):
        item = self.cv_table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _on_coord_mode_changed(self, *_):
        """Convert the values already typed; refuse the switch if that fails."""
        new_mode = self.st_coord_mode.currentData()
        old_mode = self._coord_mode
        if new_mode == old_mode:
            return
        rows = [
            (r, self._cell(r, 0), self._cell(r, 1))
            for r in range(self.cv_table.rowCount())
            if self._cell(r, 0) or self._cell(r, 1)
        ]
        planar = (
            (self.pl_lat.text().strip(), self.pl_lon.text().strip())
            if old_mode == COORD_LATLON
            else (self.pl_x0.value(), self.pl_y0.value())
        )
        has_planar = any(planar)
        try:
            converted, origin = [], None
            if rows or has_planar:
                crs = self._require_model_crs()

                def convert(a, b):
                    if old_mode == COORD_LATLON:
                        return self._latlon_to_xy(*parse_latlon(a, b), crs)
                    return self._xy_to_latlon(float(a), float(b), crs)

                converted = [(r, convert(a, b)) for r, a, b in rows]
                origin = convert(*planar) if has_planar else None
        except ValueError as exc:
            self.st_coord_mode.blockSignals(True)
            self.st_coord_mode.setCurrentIndex(self.st_coord_mode.findData(old_mode))
            self.st_coord_mode.blockSignals(False)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"入力済みの座標を変換できないため、切り替えを中止しました: {exc}",
                level=Qgis.Warning,
            )
            return

        self._coord_mode = new_mode
        digits = 7 if new_mode == COORD_LATLON else 3
        for row, values in converted:
            for column, value in enumerate(values):
                self.cv_table.setItem(row, column, QTableWidgetItem(f"{value:.{digits}f}"))
        if new_mode == COORD_LATLON:
            self.pl_lat.setText(f"{origin[0]:.7f}" if origin else "")
            self.pl_lon.setText(f"{origin[1]:.7f}" if origin else "")
        else:
            self.pl_x0.setValue(origin[0] if origin else 0.0)
            self.pl_y0.setValue(origin[1] if origin else 0.0)
        self._update_coord_widgets()

    def _split_planar_pair(self):
        pair = split_pair(self.pl_lat.text())
        if pair:
            self.pl_lat.setText(pair[0])
            self.pl_lon.setText(pair[1])

    def _split_table_pair(self, item):
        """Spread a pasted "lat, lon" over the two coordinate cells."""
        if self._coord_mode != COORD_LATLON or item.column() > 1:
            return
        pair = split_pair(item.text())
        if pair:
            row = item.row()
            self.cv_table.setItem(row, 0, QTableWidgetItem(pair[0]))
            self.cv_table.setItem(row, 1, QTableWidgetItem(pair[1]))

    def _planar_origin(self):
        """Reference outcrop (x0, y0) in the model CRS."""
        if self._coord_mode == COORD_PROJECTED:
            return self.pl_x0.value(), self.pl_y0.value()
        lat, lon = self.pl_lat.text().strip(), self.pl_lon.text().strip()
        if not (lat and lon):
            raise ValueError("基準露頭の緯度・経度を入力してください。")
        return self._latlon_to_xy(*parse_latlon(lat, lon), self._require_model_crs())

    # ------------------------------------------------------------------
    # Picking outcrops on the map
    # ------------------------------------------------------------------
    def _start_point_pick(self, target):
        self._finish_point_pick()
        self._finish_rect_pick()
        if self.st_dem_combo.currentLayer() is None:
            self.cv_pick_btn.setChecked(False)
            self._notify_missing_dem()
            return
        canvas = self.iface.mapCanvas()
        self._point_target = target
        self._point_prev_tool = canvas.mapTool()
        self._point_tool = QgsMapToolEmitPoint(canvas)
        self._point_tool.canvasClicked.connect(self._on_point_clicked)
        self._point_tool.deactivated.connect(self._finish_point_pick)
        canvas.setMapTool(self._point_tool)
        self.cv_pick_btn.setChecked(target == "table")
        notify_user(
            self.iface,
            "GeolRouteMapper",
            "地図上で露頭の位置をクリックしてください。右クリックで終了します。",
            level=Qgis.Info,
            duration=5,
        )

    def _on_point_clicked(self, point, button=Qt.LeftButton):
        if button == Qt.RightButton:
            self._finish_point_pick()
            return
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._finish_point_pick()
            return
        try:
            crs = self.iface.mapCanvas().mapSettings().destinationCrs()
            first, second = self._coord_texts(point.x(), point.y(), crs)
            z = sample_dem(dem, point.x(), point.y(), crs)
        except Exception as exc:
            log_error("Picking an outcrop failed", exc)
            notify_user(self.iface, "GeolRouteMapper", f"地点の取得に失敗: {exc}", level=Qgis.Warning)
            return

        if self._point_target == "planar":
            if self._coord_mode == COORD_LATLON:
                self.pl_lat.setText(first)
                self.pl_lon.setText(second)
            else:
                self.pl_x0.setValue(float(first))
                self.pl_y0.setValue(float(second))
            if z is not None:
                self.pl_z0.setValue(z)
            self._finish_point_pick()
        else:
            row = next(
                (
                    r
                    for r in range(self.cv_table.rowCount())
                    if not any(self._cell(r, c) for c in range(5))
                ),
                self.cv_table.rowCount(),
            )
            if row == self.cv_table.rowCount():
                self.cv_table.insertRow(row)
            values = (first, second, "" if z is None else f"{z:.2f}")
            for column, value in enumerate(values):
                self.cv_table.setItem(row, column, QTableWidgetItem(value))

        if z is None:
            notify_user(
                self.iface,
                "GeolRouteMapper",
                "指定地点の DEM が範囲外か空白（NoData）です。ベースマップ生成で DEM の空白埋めを実行するか、標高を手入力してください。",
                level=Qgis.Warning,
            )

    def _finish_point_pick(self):
        tool, self._point_tool = self._point_tool, None
        self.cv_pick_btn.setChecked(False)
        if tool is None:
            return
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() == tool:
            if self._point_prev_tool is not None:
                canvas.setMapTool(self._point_prev_tool)
            else:
                canvas.unsetMapTool(tool)

    def _fill_elevations(self):
        """Sample the DEM for rows that have a position but no elevation."""
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._notify_missing_dem()
            return
        filled, failed = 0, []
        for row in range(self.cv_table.rowCount()):
            first, second = self._cell(row, 0), self._cell(row, 1)
            if not (first and second) or self._cell(row, 2):
                continue
            try:
                crs = self._require_model_crs()
                if self._coord_mode == COORD_LATLON:
                    x, y = self._latlon_to_xy(*parse_latlon(first, second), crs)
                else:
                    x, y = float(first), float(second)
                z = sample_dem(dem, x, y, crs)
            except ValueError:
                z = None
            if z is None:
                failed.append(str(row + 1))
                continue
            self.cv_table.setItem(row, 2, QTableWidgetItem(f"{z:.2f}"))
            filled += 1
        message = f"{filled} 点の標高を DEM から入力しました。"
        if failed:
            message += f" {', '.join(failed)} 行目は DEM が範囲外か空白（NoData）のため取得できません。空白埋めを実行するか、標高を手入力してください。"
        notify_user(
            self.iface,
            "GeolRouteMapper",
            message,
            level=Qgis.Warning if failed else Qgis.Success,
        )

    def _set_dip_choices(self, current):
        choices = dip_direction_choices(
            self.pl_strike_angle.value(), self.pl_strike_side.currentText()
        )
        self.pl_dip_dir.blockSignals(True)
        self.pl_dip_dir.clear()
        self.pl_dip_dir.addItems(choices)
        self.pl_dip_dir.setCurrentIndex(max(0, self.pl_dip_dir.findText(current)))
        self.pl_dip_dir.blockSignals(False)

    def _show_japanese_strike(self, *_):
        """Reflect the RHR value in the pull-downs."""
        if self._syncing_strike:
            return
        angle, side, direction = parts_from_rhr(self.pl_strike.value())
        for widget in (self.pl_strike_angle, self.pl_strike_side):
            widget.blockSignals(True)
        self.pl_strike_angle.setValue(angle)
        self.pl_strike_side.setCurrentText(side)
        for widget in (self.pl_strike_angle, self.pl_strike_side):
            widget.blockSignals(False)
        self._set_dip_choices(direction)

    def _apply_japanese_parts(self, *_):
        """Set the RHR value from the pull-downs."""
        previous = self.pl_dip_dir.currentText()
        if self.sender() is not self.pl_dip_dir:
            self._set_dip_choices(previous)
        self._syncing_strike = True
        try:
            self.pl_strike.setValue(
                rhr_from_parts(
                    self.pl_strike_angle.value(),
                    self.pl_strike_side.currentText(),
                    self.pl_dip_dir.currentText(),
                )
            )
        finally:
            self._syncing_strike = False

    # -- planar outcrop from a point layer -------------------------------
    def _build_planar_import(self, page):
        box = QgsCollapsibleGroupBox("点レイヤから読込", page)
        box.setSaveCollapsedState(False)
        form = QFormLayout(box)
        self.pl_import_layer = QgsMapLayerComboBox(box)
        self.pl_import_layer.setFilters(QgsMapLayerProxyModel.PointLayer)
        form.addRow("点レイヤ:", self.pl_import_layer)
        self.pl_convention = QComboBox(box)
        for text, key in (
            ("右手則の方位角（度）", CONVENTION_RHR),
            ("日本式（N30E 50W）", CONVENTION_JAPANESE),
            ("正負の傾斜（asset 式）", CONVENTION_SIGNED),
        ):
            self.pl_convention.addItem(text, key)
        _shrinkable(self.pl_convention)
        form.addRow("属性の表記:", self.pl_convention)
        button = QPushButton("この点の走向・傾斜を読み込む", box)
        button.setToolTip("点が複数あるときは、一覧から 1 点を選びます。")
        button.clicked.connect(self._on_import_planar)
        form.addRow(button)
        return box

    def _choose_feature(self, layer, features):
        """Ask which of several points is the reference outcrop."""
        field = next(
            (f.name() for f in layer.fields() if f.name().lower() in ("name", "名前")), None
        )
        labels = [
            f"{feature.id()}: {feature[field]}" if field else f"地物 {feature.id()}"
            for feature in features
        ]
        label, accepted = QInputDialog.getItem(
            self, "露頭の選択", "基準にする露頭:", labels, 0, False
        )
        return [features[labels.index(label)]] if accepted else []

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

    def _apply_planar_notation(self):
        text = self.pl_attitude.text().strip()
        if not text:
            return
        try:
            strike, dip = parse_japanese_attitude(text)
        except ValueError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
            return
        # Keep the typed text while the two values are applied one by one.
        self._applying_notation = True
        try:
            self.pl_strike.setValue(strike)
            self.pl_dip.setValue(dip)
        finally:
            self._applying_notation = False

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
                include_metadata=True,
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
                include_metadata=True,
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

    def _add_table_row(self):
        row = self.cv_table.rowCount()
        self.cv_table.insertRow(row)
        self._set_row_enabled(row, True)

    def _row_enabled(self, row):
        item = self.cv_table.item(row, 5)
        if item is None:
            return True
        return item.checkState() != Qt.Unchecked

    def _set_row_enabled(self, row, enabled=True):
        item = self.cv_table.item(row, 5)
        if item is None:
            item = QTableWidgetItem("")
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.cv_table.setItem(row, 5, item)
        item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)

    def _fill_table(self, rows, source_crs=None):
        """Fill the table from (x, y, z, strike, dip[, meta]) rows given in ``source_crs``."""
        if rows:
            if source_crs is None or not source_crs.isValid():
                source_crs = self._require_model_crs()
            converted = []
            skipped = 0
            for row in rows:
                meta = row[5] if len(row) > 5 and isinstance(row[5], dict) else {}
                if normalize_role(meta.get("role", "boundary")) == "dip_only":
                    skipped += 1
                    continue
                converted.append(([*self._coord_texts(row[0], row[1], source_crs), *row[2:5]], meta))
            if skipped:
                notify_user(
                    self.iface,
                    "GeolRouteMapper",
                    f"役割が「層内（dip_only）」の {skipped} 点は、対応を終了したため読み込みません。",
                    level=Qgis.Warning,
                )
        else:
            converted = []
        self.cv_table.setRowCount(max(3, len(converted)))
        self.cv_table.clearContents()
        for r_idx in range(self.cv_table.rowCount()):
            self._set_row_enabled(r_idx, True)
        for r_idx, (row_vals, meta) in enumerate(converted):
            for c_idx, val in enumerate(row_vals[:5]):
                self.cv_table.setItem(r_idx, c_idx, QTableWidgetItem(str(val)))

    def _remove_selected_table_row(self):
        row = self.cv_table.currentRow()
        if row >= 0 and self.cv_table.rowCount() > 1:
            self.cv_table.removeRow(row)
            self._on_input_edited()

    def _read_curved_rows(self, require_attitudes=False):
        """Read enabled outcrop rows from cv_table, skipping blank/unchecked rows."""
        pts, attitudes, _ = self._read_table_records(require_attitudes=require_attitudes)
        return pts, attitudes

    def _read_table_records(self, require_attitudes=False):
        """Read enabled outcrop rows with role and lithology metadata."""
        pts = []
        attitudes = []
        records = []
        for r in range(self.cv_table.rowCount()):
            if not self._row_enabled(r):
                continue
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
                z = float(texts[2])
                if self._coord_mode == COORD_LATLON:
                    x, y = self._latlon_to_xy(
                        *parse_latlon(texts[0], texts[1]), self._require_model_crs()
                    )
                else:
                    x, y = float(texts[0]), float(texts[1])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    raise ValueError("有限の数値を入力してください。")
            except ValueError as exc:
                raise ValueError(f"露頭テーブル {r + 1} 行目の座標: {exc}") from exc
            pts.append((x, y, z))

            has_strike = texts[3] != ""
            has_dip = texts[4] != ""
            strike = dip = None
            if require_attitudes or has_strike or has_dip:
                combined = has_strike and not has_dip and not _is_float(texts[3])
                if not (combined or (has_strike and has_dip)):
                    raise ValueError(
                        f"露頭テーブル {r + 1} 行目の走向または傾斜が片方のみ未入力です。"
                    )
                try:
                    strike, dip = parse_attitude(texts[3], texts[4])
                except ValueError as exc:
                    raise ValueError(f"露頭テーブル {r + 1} 行目: {exc}") from exc
                attitudes.append((x, y, z, strike, dip))

            records.append(
                {
                    "x": x,
                    "y": y,
                    "z": z,
                    "strike": strike,
                    "dip": dip,
                }
            )

        return pts, attitudes, records

    def _planar_fields_unset(self):
        if self._coord_mode == COORD_LATLON:
            return not (self.pl_lat.text().strip() or self.pl_lon.text().strip())
        return (
            self.pl_x0.value() == 0.0
            and self.pl_y0.value() == 0.0
            and self.pl_z0.value() == 0.0
        )

    def _planar_from_table(self):
        """Return (x0, y0, z0, strike, dip) from the first enabled row with an attitude, or None."""
        _, _, records = self._read_table_records(require_attitudes=False)
        for rec in records:
            if rec["strike"] is not None and rec["dip"] is not None:
                return rec["x"], rec["y"], rec["z"], rec["strike"], rec["dip"]
        return None

    def _execute_structure_trial(self, dem, trial_data, save_json=True):
        """Execute planar/curved modeling, register group, and optionally save JSON."""
        proj_dem = ensure_projected_dem(dem, iface=self.iface)
        model_name = (trial_data.get("model_name") or "hypothesis").strip()
        trial_index = next_trial_index(
            self._trials_dir(),
            trial_groups.all_group_names(QgsProject.instance().layerTreeRoot()),
        )
        group_name = f"{self.TRIAL_GROUP_PREFIX}{trial_index:02d}_{model_name}"

        work_dir = tempfile.mkdtemp(prefix="geol_hyp_")
        stratum_path = os.path.join(work_dir, f"{safe_stem(group_name)}_stratum.tif")
        trial_data = reproject_trial(trial_data, proj_dem.crs())
        mode = trial_data["mode"]
        # Trials saved before this correction existed are redrawn unchanged.
        p = corrected_params(
            mode, trial_data["params"], trial_data.get("azimuth_correction_deg", 0.0)
        )

        dem_path = proj_dem.source()
        extent = trial_data.get("extent")
        if extent:
            rect = QgsRectangle(*extent)
            source_crs = QgsCoordinateReferenceSystem(trial_data.get("crs", ""))
            if source_crs.isValid() and source_crs != proj_dem.crs():
                rect = QgsCoordinateTransform(
                    source_crs, proj_dem.crs(), QgsProject.instance()
                ).transformBoundingBox(rect)
            extent = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
            dem_path = clip_dem_to_extent(
                dem_path, extent, os.path.join(work_dir, "dem_clip.tif")
            )

        model = get_model(mode)
        model.validate(p)

        def compute():
            model.build(dem_path, stratum_path, p)

        interval = trial_data.get("contour_interval", 10.0)

        def compute_and_extract(report):
            report(5, "地層面を計算しています…")
            compute()
            report(55, "地層等高線・境界線を抽出しています…")
            raw = extract_stratum_contours_and_boundary(
                dem_path,
                stratum_path,
                output_dir=work_dir,
                contour_interval=interval,
                model_name=group_name,
                extent=extent,
                load_layers=False,
            )
            report(95, "レイヤを読み込んでいます…")
            return raw

        try:
            raw_res = run_with_progress(compute_and_extract, "地層面を計算しています…", self)
        except CancelledError:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise

        self._trial_rasters[group_name] = {
            "dem": dem_path,
            "stratum": stratum_path,
            "crs": crs_text(proj_dem.crs()),
        }
        res = load_stratum_contour_layers(raw_res, group_name)
        self._no_boundary_note = ""
        if not res["boundary_layer"].featureCount():
            low, high = _value_range(stratum_path)
            ground_low, ground_high = _value_range(dem_path)
            self._no_boundary_note = (
                f"地層面が地形と交わらないため、境界線はありません（地層面 {low:.0f}〜{high:.0f} m、"
                f"地形 {ground_low:.0f}〜{ground_high:.0f} m）。標高と傾斜の向きを確認してください。"
            )
        extra_layers = []
        worst_misfit = None
        outcrops = trial_outcrops(trial_data)
        boundary = res["boundary_layer"]
        if outcrops:
            outcrop_layer, worst_misfit = create_outcrop_layer(
                outcrops,
                stratum_path,
                proj_dem.crs(),
                f"Outcrops_{group_name}",
                grid_strikes=[o[3] for o in trial_outcrops({**trial_data, "params": p})],
            )
            extra_layers.insert(0, outcrop_layer)
        saved = {
            layer.name(): layer
            for layer in persist_layers(
                [res["stratum_contours_layer"], boundary, *extra_layers],
                outputs_dir(default_trials_dir()),
                group_name,
            )
        }
        group = register_hypothesis_group(
            group_name,
            saved.pop(f"Stratum_Contours_{group_name}", None),
            saved.pop(f"Geologic_Boundary_{group_name}", None),
            extra_layers=list(saved.values()),
            model_name=model_name,
        )
        summary = self._summarise(trial_data)
        if worst_misfit is not None and worst_misfit >= 0.5:
            summary += f" 最大差 {worst_misfit:.1f} m"
        if trial_data.get("declination_west_deg"):
            summary += f" 偏角W{trial_data['declination_west_deg']:.1f}"
        group.setCustomProperty(trial_groups.SUMMARY_KEY, summary)
        group.setCustomProperty(
            TRIAL_KEY,
            json.dumps({**trial_data, "crs": crs_text(proj_dem.crs()), "extent": extent}),
        )
        # Grid strikes, so that sections can project them.
        group.setCustomProperty(
            OUTCROPS_KEY, json.dumps(trial_outcrops({**trial_data, "params": p}))
        )
        self.sync_hypothesis_groups(active_group_name=group_name)

        if save_json:
            payload = dict(trial_data)
            payload["group_name"] = group_name
            payload["dem_source"] = dem.source()
            payload["crs"] = crs_text(proj_dem.crs())
            if extent:
                payload["extent"] = extent
            save_trial_json(
                payload,
                trials_dir=self._trials_dir(),
                trial_index=trial_index,
            )

        return group_name

    def _on_run_structure_model(self):
        self._clear_error_highlight()
        dem = self.st_dem_combo.currentLayer()
        if dem is None:
            self._highlight_error("入力DEMを選択してください。")
            self._notify_missing_dem()
            return
        if not self._dem_usable(dem):
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            model_name = self.st_model_name.currentText().strip() or "hypothesis"
            c_interval = self.st_contour_interval.value()
            if self.st_radio_planar.isChecked():
                from_table = self._planar_from_table() if self._planar_fields_unset() else None
                if from_table is not None:
                    x0, y0, z0, strike_deg, dip_deg = from_table
                else:
                    x0, y0 = self._planar_origin()
                    z0 = self.pl_z0.value()
                    strike_deg = self.pl_strike.value()
                    dip_deg = self.pl_dip.value()
                trial_data = {
                    "model_name": model_name,
                    "mode": "planar",
                    "contour_interval": c_interval,
                    "params": {
                        "x0": x0,
                        "y0": y0,
                        "z0": z0,
                        "strike_deg": strike_deg,
                        "dip_deg": dip_deg,
                    },
                    "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
                }
            else:
                pts, attitudes = self._read_curved_rows(require_attitudes=True)
                trial_data = {
                    "model_name": model_name,
                    "mode": "curved",
                    "contour_interval": c_interval,
                    "params": {
                        "interpolation": "dip_constrained",
                        "control_points": [list(pt) for pt in pts],
                        "outcrop_attitudes": [list(att) for att in attitudes],
                    },
                    "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
                }

            self._add_range_settings(trial_data, dem)
            self._add_latlon(trial_data)
            self._add_azimuth_correction(trial_data)
            group_name = self._execute_structure_trial(dem, trial_data, save_json=True)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"仮説グループ「{group_name}」を作成・保存しました。"
                + self._unsaved_note()
                + self._no_boundary_note,
                level=Qgis.Warning if self._no_boundary_note else Qgis.Success,
                duration=10 if self._no_boundary_note else 5,
            )
        except CancelledError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
        except CancelledError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
        except Exception as exc:
            log_error("Structure modeling failed", exc)
            self._highlight_error(exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"地層モデル作図エラー: {exc}",
                level=Qgis.Critical,
            )
        finally:
            QApplication.restoreOverrideCursor()

    def _add_latlon(self, trial_data):
        """Record latitude/longitude next to the model coordinates in the JSON."""
        crs = self._require_model_crs()
        params = trial_data["params"]
        if trial_data["mode"] == "planar":
            params["origin_latlon"] = list(
                self._xy_to_latlon(params["x0"], params["y0"], crs)
            )
        else:
            params["control_points_latlon"] = [
                list(self._xy_to_latlon(point[0], point[1], crs))
                for point in params["control_points"]
            ]

    def _add_azimuth_correction(self, trial_data):
        """Record how entered strikes map to grid north (reused on reload)."""
        params = trial_data["params"]
        x, y = get_model(trial_data["mode"]).anchor_xy(params)
        west = self.st_declination.value()
        trial_data["declination_west_deg"] = west
        trial_data["azimuth_correction_deg"] = azimuth_correction(
            west, x, y, self._require_model_crs()
        )

    def _add_range_settings(self, trial_data, dem):
        """Add the modeling extent."""
        if self._extent is None:
            return
        target = ensure_projected_dem(dem, iface=self.iface).crs()
        rect = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(self._extent[1]), target, QgsProject.instance()
        ).transformBoundingBox(self._extent[0])
        trial_data["extent"] = [
            rect.xMinimum(),
            rect.yMinimum(),
            rect.xMaximum(),
            rect.yMaximum(),
        ]
        trial_data["crs"] = crs_text(target)

    def _on_load_trial_json(self):
        json_path, _ = QFileDialog.getOpenFileName(
            self,
            "試行パラメータJSONを選択",
            self._trials_dir(),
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
                f"試行JSONから「{group_name}」を再描画しました。" + self._no_boundary_note,
                level=Qgis.Warning if self._no_boundary_note else Qgis.Success,
                duration=5,
            )
        except CancelledError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
        except CancelledError as exc:
            notify_user(self.iface, "GeolRouteMapper", str(exc), level=Qgis.Warning)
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
        self.st_model_name.setCurrentText(str(trial_data.get("model_name", "hypothesis")))
        self.st_contour_interval.setValue(float(trial_data.get("contour_interval", 10.0)))
        p = trial_data.get("params", {})

        self.st_declination.setValue(float(trial_data.get("declination_west_deg", 0.0)))
        crs = trial_data.get("crs", "")
        extent = trial_data.get("extent")
        self._set_extent((QgsRectangle(*extent), crs) if extent else None)

        if trial_data.get("mode") == "planar":
            self.st_radio_planar.setChecked(True)
            x0, y0 = float(p.get("x0", 0.0)), float(p.get("y0", 0.0))
            source = QgsCoordinateReferenceSystem(crs)
            if not source.isValid():
                source = self._require_model_crs()
            if self._coord_mode == COORD_LATLON:
                lat, lon = self._coord_texts(x0, y0, source)
                self.pl_lat.setText(lat)
                self.pl_lon.setText(lon)
            else:
                x_text, y_text = self._coord_texts(x0, y0, source)
                self.pl_x0.setValue(float(x_text))
                self.pl_y0.setValue(float(y_text))
            self.pl_z0.setValue(float(p.get("z0", 0.0)))
            self.pl_strike.setValue(float(p.get("strike_deg", 0.0)))
            self.pl_dip.setValue(float(p.get("dip_deg", 30.0)))
        else:
            self.st_radio_curved.setChecked(True)
            self._fill_table(_table_rows(p), QgsCoordinateReferenceSystem(crs))

    def _summarise(self, trial_data):
        """One line describing a trial in the list."""
        return get_model(trial_data["mode"]).summary(trial_data["params"])

    def _trial_group(self, name):
        for group in trial_groups.list_trials(QgsProject.instance().layerTreeRoot()):
            if group.name() == name:
                return group
        return None

    def sync_hypothesis_groups(self, active_group_name=None):
        """Rebuild the trial list from the layer tree."""
        groups = trial_groups.list_trials(QgsProject.instance().layerTreeRoot())
        names = [group.name() for group in groups]

        active = active_group_name or self._active_trial
        if active not in names:
            visible = [group.name() for group in groups if group.isVisible()]
            active = visible[0] if visible else (names[-1] if names else None)

        tree = self.st_hyp_tree
        tree.blockSignals(True)
        tree.clear()
        for group in groups:
            name = group.name()
            label = str(group.customProperty(LABEL_KEY, ""))
            summary = str(group.customProperty(trial_groups.SUMMARY_KEY, ""))
            item = QTreeWidgetItem(tree, [name, f"{label}: {summary}" if label else summary])
            item.setData(0, Qt.UserRole, ("trial", name))
            if name == active:
                tree.setCurrentItem(item)
        tree.blockSignals(False)

        combo = self.st_model_name
        current = combo.currentText()
        for group in groups:
            model = trial_groups.model_name_of(group)
            if combo.findText(model) < 0:
                combo.addItem(model)
        combo.setCurrentText(current)

        self._active_trial = active
        if active is not None:
            self.set_exclusive_hypothesis_visibility(active)

    def set_exclusive_hypothesis_visibility(self, active_group_name):
        """Show only the selected trial and hide all other trials."""
        for group in trial_groups.list_trials(QgsProject.instance().layerTreeRoot()):
            shown = group.name() == active_group_name
            group.setItemVisibilityChecked(shown)
            if shown and group.parent() is not None:
                group.parent().setItemVisibilityChecked(True)

    def _on_hypothesis_selected(self, item, _previous=None):
        if item is None:
            return
        kind, name = item.data(0, Qt.UserRole)
        if kind == "trial":
            # Ctrl-clicking more trials only selects them for comparison.
            if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
                return
            self._end_comparison()
            self._active_trial = name
            self.set_exclusive_hypothesis_visibility(name)

    def _forget_trials(self, names):
        for name in names:
            self._trial_rasters.pop(name, None)

    def _on_delete_hypothesis(self):
        item = self.st_hyp_tree.currentItem()
        if item is None:
            return
        _, name = item.data(0, Qt.UserRole)
        answer = QMessageBox.question(
            self,
            "試行の削除",
            f"試行「{name}」を地図から削除します。JSON は残ります。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        group = self._trial_group(name)
        if group is not None:
            trial_groups.remove_trial(group)
        self._forget_trials([name])
        self.sync_hypothesis_groups()
