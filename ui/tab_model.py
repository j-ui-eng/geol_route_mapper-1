# -*- coding: utf-8 -*-
"""Tab 2: structure modeling and trial comparison."""

import json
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
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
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
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)
from qgis.gui import (
    QgsCollapsibleGroupBox,
)
from ..core import trial_groups
from ..core.azimuth import (
    azimuth_correction,
    corrected_params,
)
from ..core.coordinates import (
    parse_latlon,
    split_pair,
)
from ..core.outcrop_import import (
    sample_dem,
)
from ..core.outcrop_points import (
    create_attitude_layer,
    create_outcrop_layer,
    trial_attitudes,
    trial_outcrops,
)
from ..core.persistence import (
    outputs_dir,
    persist_layers,
    safe_stem,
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
from .theme import mark_hint
from .outcrop_table import COL_ENABLED
from .common import (
    _style_primary,
    COORD_LATLON,
    COORD_PROJECTED,
    WGS84,
    OUTCROPS_KEY,
    _shrinkable,
    _value_range,
    _table_rows,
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

        # Step 1: Outcrops (declination, map-click entry, the list, reading from data)
        data_box = QGroupBox("1. 露頭", tab)
        data_layout = QVBoxLayout(data_box)
        data_form = QFormLayout()

        self.st_coord_mode = QComboBox(data_box)
        self.st_coord_mode.addItem("緯度経度 (WGS84 / JGD2011)", COORD_LATLON)
        self.st_coord_mode.addItem("DEM の座標系 (X, Y: m)", COORD_PROJECTED)
        _shrinkable(self.st_coord_mode)
        data_form.addRow("座標の表示:", self.st_coord_mode)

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
        data_layout.addLayout(data_form)
        data_layout.addWidget(self._build_outcrop_list(data_box))
        vbox.addWidget(data_box)

        # Step 2: Model (plane from one row, or boundary + surrounding attitudes)
        method_box = QGroupBox("2. モデル", tab)
        method_layout = QVBoxLayout(method_box)
        self.st_radio_planar = QRadioButton("平面（基準にする 1 露頭）", method_box)
        self.st_radio_curved = QRadioButton("境界＋周囲姿勢", method_box)
        self.st_radio_planar.setChecked(True)
        method_layout.addWidget(self.st_radio_planar)
        method_layout.addWidget(self.st_radio_curved)
        self.pl_method_panel = self._build_planar_method_panel(method_box)
        method_layout.addWidget(self.pl_method_panel)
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
        self._table_crs = self._model_crs()  # the system the table's X/Y are written in
        self.st_dem_combo.layerChanged.connect(self._on_dem_changed)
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
        self.pl_method_panel.setVisible(index == 0)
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
        outer = QGroupBox("3. 出力設定", parent)
        column = QVBoxLayout(outer)
        column.setContentsMargins(6, 6, 6, 6)

        out_form = QFormLayout()
        self.st_model_name = QComboBox(outer)
        self.st_model_name.setEditable(True)
        self.st_model_name.setInsertPolicy(QComboBox.NoInsert)
        self.st_model_name.addItems(trial_groups.MODEL_PRESETS)
        self.st_model_name.setToolTip(
            "仮説をまとめるグループ名（例: Monoclinic, Fold, FmA_Base）です。\n"
            "レイヤパネルの試行グループ名「Trial_NN_<名前>」になります。"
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

    def _start_rect_pick(self, selector=None):
        self._end_pick()
        self._finish_rect_pick()
        self._rect_target = selector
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

    def _build_curved_method_panel(self, parent):
        panel = QWidget(parent)
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(0, 0, 0, 0)
        note = QLabel(
            "対象境界の露頭（位置）を通り、周囲の姿勢の平均に沿って境界面を引きます。"
            "角度ではなく法線を平均します。",
            panel,
        )
        mark_hint(note)
        vbox.addWidget(note)
        vbox.addWidget(self._build_boundary_choices(panel))
        return panel

    def _build_planar_method_panel(self, parent):
        panel = QWidget(parent)
        form = QFormLayout(panel)
        form.setContentsMargins(0, 0, 0, 0)
        note = QLabel("基準の露頭の走向・傾斜から、1 枚の平面で解析します。", panel)
        mark_hint(note)
        form.addRow(note)
        form.addRow("基準露頭:", self._build_reference_combo(panel))
        self.cv_table.itemChanged.connect(self._refresh_reference)
        return panel

    def _build_outcrop_list(self, parent):
        """The single outcrop list: map-click entry, reading from data, and the table."""
        page = QWidget(parent)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.addWidget(self._build_pick_button(page))
        vbox.addWidget(self._build_import_box(page))

        self.cv_table = QTableWidget(3, 8, page)
        self.cv_table.setMinimumHeight(224)  # header and about six rows
        header = self.cv_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(COL_ENABLED, QHeaderView.ResizeToContents)
        header.moveSection(COL_ENABLED, 7)  # the "use" check box is shown last
        for r in range(self.cv_table.rowCount()):
            self._set_row_enabled(r, True)
        self.cv_table.itemChanged.connect(self._split_table_pair)
        vbox.addWidget(self.cv_table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("行を追加", page)
        add_btn.clicked.connect(self._add_table_row)
        del_btn = QPushButton("選択行削除", page)
        del_btn.clicked.connect(self._remove_selected_table_row)
        clear_btn = QPushButton("全消去", page)
        clear_btn.clicked.connect(self._clear_table)
        fill_z = QPushButton("空の標高を DEM から補完", page)
        fill_z.clicked.connect(self._fill_elevations)
        for button in (add_btn, del_btn, clear_btn, fill_z):
            btn_row.addWidget(button)
        vbox.addLayout(btn_row)
        vbox.addWidget(self._build_row_attitude(page))

        hint = QLabel(
            "地図で露頭を追加すると、種別（境界／姿勢）・区分（境界は A/B、姿勢は A）・走向傾斜"
            "（N30E 50W や 30/50）を続けて入力できます。表は直接編集でき、境界の走向・傾斜は空でかまいません。",
            page,
        )
        mark_hint(hint)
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
        names = ["緯度", "経度"] if latlon else ["X (m)", "Y (m)"]
        self.cv_table.setHorizontalHeaderLabels(
            names + ["Z (m)", "走向", "傾斜 (°)", "使用", "種別", "区分"]
        )
        crs = self._model_crs()
        if crs is None:
            text = "入力DEMを選ぶと、計算に使う座標系を表示します。"
        elif latlon:
            text = f"緯度経度は {crs.authid()} に変換して計算します。"
        else:
            text = f"X は東向き、Y は北向き（{crs.authid()}）。"
        self.st_coord_label.setText(text)

    def _on_dem_changed(self, *_):
        """A DEM in another system: offer to convert the X/Y already in the table (UI only)."""
        old, new = self._table_crs, self._model_crs()
        self._update_coord_widgets()
        self._table_crs = new
        if self._coord_mode != COORD_PROJECTED or old is None or new is None or old == new:
            return
        rows = [r for r in range(self.cv_table.rowCount()) if self._cell(r, 0) and self._cell(r, 1)]
        if not rows:
            return
        answer = QMessageBox.question(
            self, "座標系の変更",
            f"入力 DEM の座標系が {old.authid()} から {new.authid()} に変わりました。\n"
            "表の X・Y を新しい座標系へ変換しますか？（「いいえ」は数値をそのまま残します）",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        transform = QgsCoordinateTransform(old, new, QgsProject.instance())
        try:
            points = [(r, transform.transform(QgsPointXY(float(self._cell(r, 0)), float(self._cell(r, 1))))) for r in rows]
        except Exception as exc:  # a half-typed cell or a failed transform
            notify_user(self.iface, "GeolRouteMapper", f"座標を変換できませんでした: {exc}", level=Qgis.Warning)
            return
        self.cv_table.blockSignals(True)
        try:
            for r, point in points:
                self.cv_table.setItem(r, 0, QTableWidgetItem(f"{point.x():.2f}"))
                self.cv_table.setItem(r, 1, QTableWidgetItem(f"{point.y():.2f}"))
        finally:
            self.cv_table.blockSignals(False)
        self._on_input_edited()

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
        try:
            converted = []
            if rows:
                crs = self._require_model_crs()

                def convert(a, b):
                    if old_mode == COORD_LATLON:
                        return self._latlon_to_xy(*parse_latlon(a, b), crs)
                    return self._xy_to_latlon(float(a), float(b), crs)

                converted = [(r, convert(a, b)) for r, a, b in rows]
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
        self._update_coord_widgets()

    def _split_table_pair(self, item):
        """Spread a pasted "lat, lon" over the two coordinate cells."""
        if self._coord_mode != COORD_LATLON or item.column() > 1:
            return
        pair = split_pair(item.text())
        if pair:
            row = item.row()
            self.cv_table.setItem(row, 0, QTableWidgetItem(pair[0]))
            self.cv_table.setItem(row, 1, QTableWidgetItem(pair[1]))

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

    def _compute_stratum(self, mode, params, dem_path, stratum_path, work_dir, group_name, interval):
        """Build the stratum surface and its contours in a worker thread, with a progress bar."""
        model = get_model(mode)
        model.validate(params)
        notes = {}

        def compute_and_extract(report):
            report(5, "地層面を計算しています…")
            model.build(dem_path, stratum_path, params, notes)
            report(55, "地層等高線・境界線を抽出しています…")
            raw = extract_stratum_contours_and_boundary(
                dem_path,
                stratum_path,
                output_dir=work_dir,
                contour_interval=interval,
                model_name=group_name,
                load_layers=False,
            )
            report(95, "レイヤを読み込んでいます…")
            return raw

        try:
            return run_with_progress(compute_and_extract, "地層面を計算しています…", self), notes
        except CancelledError:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise

    @staticmethod
    def _no_boundary_message(stratum_path, dem_path):
        """Why a trial has no boundary line, with the elevation ranges of both surfaces."""
        low, high = _value_range(stratum_path)
        ground_low, ground_high = _value_range(dem_path)
        return (
            f"地層面が地形と交わらないため、境界線はありません（地層面 {low:.0f}〜{high:.0f} m、"
            f"地形 {ground_low:.0f}〜{ground_high:.0f} m）。標高と傾斜の向きを確認してください。"
        )

    def _trial_summary(self, trial_data, worst_misfit):
        """The one-line text shown for a trial in the list."""
        summary = self._summarise(trial_data)
        if worst_misfit is not None and worst_misfit >= 0.5:
            summary += f" 最大差 {worst_misfit:.1f} m"
        if trial_data.get("declination_west_deg"):
            summary += f" 偏角W{trial_data['declination_west_deg']:.1f}"
        return summary

    def _execute_structure_trial(self, dem, trial_data, save_json=True, executed_by="ui"):
        """Execute planar/curved modeling, register group, and optionally save JSON.

        ``executed_by`` (``"ui"`` or ``"api"``) is kept in the trial JSON. After the run,
        ``self._last_trial`` holds ``worst_misfit_m`` and ``json_path`` for the caller.
        """
        proj_dem = ensure_projected_dem(dem, iface=self.iface)
        model = get_model(trial_data["mode"])
        model_name = (trial_data.get("model_name") or "hypothesis").strip()
        trial_index = next_trial_index(
            self._trials_dir(),
            trial_groups.all_group_names(QgsProject.instance().layerTreeRoot()),
        )
        group_name = f"{self.TRIAL_GROUP_PREFIX}{trial_index:02d}_{model_name}"

        work_dir = tempfile.mkdtemp(prefix="geol_hyp_")
        stratum_path = os.path.join(work_dir, f"{safe_stem(group_name)}_stratum.tif")
        trial_data = {**reproject_trial(trial_data, proj_dem.crs()), "executed_by": executed_by}
        mode = trial_data["mode"]
        # Trials saved before this correction existed are redrawn unchanged.
        p = corrected_params(
            mode, trial_data["params"], trial_data.get("azimuth_correction_deg", 0.0)
        )

        dem_path = proj_dem.source()
        raw_res, notes = self._compute_stratum(
            mode, p, dem_path, stratum_path, work_dir, group_name,
            trial_data.get("contour_interval", 10.0),
        )

        self._trial_rasters[group_name] = {
            "dem": dem_path,
            "stratum": stratum_path,
            "crs": crs_text(proj_dem.crs()),
        }
        res = load_stratum_contour_layers(raw_res, group_name)
        self._no_boundary_note = (
            "" if res["boundary_layer"].featureCount()
            else self._no_boundary_message(stratum_path, dem_path)
        )
        extra_layers = []
        worst_misfit = None
        outcrops = trial_outcrops(trial_data)
        boundary = res["boundary_layer"]
        if outcrops:
            # A boundary trial draws its attitudes on the Attitudes_ layer; points only here.
            bare = mode == "boundary"
            outcrop_layer, worst_misfit = create_outcrop_layer(
                [(*o[:3], None, None) for o in outcrops] if bare else outcrops,
                stratum_path,
                proj_dem.crs(),
                f"Outcrops_{group_name}",
                grid_strikes=None if bare else [o[3] for o in trial_outcrops({**trial_data, "params": p})],
                modeled=model.surface_at(p, outcrops),
            )
            extra_layers.insert(0, outcrop_layer)
        checks = model.diagnose(p)
        attitudes = trial_attitudes(trial_data, p)
        if attitudes:
            extra_layers.insert(
                0,
                create_attitude_layer(
                    attitudes, proj_dem.crs(), f"Attitudes_{group_name}", checks.get("outlier_checks")
                ),
            )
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
        group.setCustomProperty(
            trial_groups.SUMMARY_KEY, self._trial_summary(trial_data, worst_misfit)
        )
        group.setCustomProperty(
            TRIAL_KEY,
            json.dumps({**trial_data, "crs": crs_text(proj_dem.crs())}),
        )
        # Grid strikes, so that sections can project them.
        group.setCustomProperty(
            OUTCROPS_KEY, json.dumps(trial_outcrops({**trial_data, "params": p}))
        )
        self.sync_hypothesis_groups(active_group_name=group_name)

        json_path = None
        if save_json:
            json_path = save_trial_json(
                {
                    **trial_data,
                    "group_name": group_name,
                    "dem_source": dem.source(),
                    "crs": crs_text(proj_dem.crs()),
                },
                trials_dir=self._trials_dir(),
                trial_index=trial_index,
            )
        self._last_trial = {
            "worst_misfit_m": worst_misfit,
            "json_path": json_path,
            "warnings": [*notes.get("warnings", []), *checks.get("warnings", [])],
            "side_check": checks.get("side_check"),
            "outlier_checks": checks.get("outlier_checks"),
        }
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
                reference = self._planar_reference()
                if reference is None:
                    raise ValueError(
                        "平面の基準にする露頭がありません。表に走向・傾斜のある行を入れてください。"
                    )
                x0, y0, z0, strike_deg, dip_deg = reference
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
                trial_data = {
                    "model_name": model_name,
                    "mode": "boundary",
                    "contour_interval": c_interval,
                    "params": {
                        "outcrops": self._read_boundary_outcrops(),
                        "target_boundary": self.bd_target.currentText(),
                        "attitude_labels": self._selected_reference_labels(),
                        "smoothness": self.bd_smoothness.currentData(),
                        "suppress_outliers": self.bd_suppress.isChecked(),
                        "integration": self.bd_integration.currentData(),
                    },
                    "style": {"boundary_color": "#D32F2F", "contour_color": "#7B1FA2"},
                }

            self._add_latlon(trial_data)
            self._add_azimuth_correction(trial_data)
            group_name = self._execute_structure_trial(dem, trial_data, save_json=True)
            caution = self._no_boundary_note + self._show_run_warnings()
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"仮説グループ「{group_name}」を作成・保存しました。" + self._unsaved_note() + caution,
                level=Qgis.Warning if caution else Qgis.Success,
                duration=10 if caution else 5,
            )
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

    def _show_run_warnings(self):
        """Put the warnings of the last run in the status line; return them as one text."""
        text = " ".join(self._last_trial.get("warnings") or [])
        self.st_status.setText(text)
        return text

    def _add_latlon(self, trial_data):
        """Record latitude/longitude next to the model coordinates in the JSON."""
        crs = self._require_model_crs()
        params = trial_data["params"]
        if trial_data["mode"] == "planar":
            params["origin_latlon"] = list(
                self._xy_to_latlon(params["x0"], params["y0"], crs)
            )
        else:
            points = params.get("outcrops") or params["control_points"]
            params["control_points_latlon"] = [
                list(self._xy_to_latlon(point[0], point[1], crs)) for point in points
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
        if not self._dem_usable(dem):
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            trial_data = load_trial_json(json_path)
            if not self._apply_trial_data_to_ui(trial_data):
                return
            group_name = self._execute_structure_trial(dem, trial_data, save_json=False)
            caution = self._no_boundary_note + self._show_run_warnings()
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"試行JSONから「{group_name}」を再描画しました。" + caution,
                level=Qgis.Warning if caution else Qgis.Success,
                duration=10 if caution else 5,
            )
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

    def _apply_trial_data_to_ui(self, trial_data, table_policy="ask"):
        """Put a trial's settings back into the inputs; False when the person cancelled.

        A plane becomes one table row: ``table_policy`` is ``"ask"`` (UI) or ``"append"``
        (API, never a dialog) and only matters when the table already has several rows.
        """
        p = trial_data.get("params", {})
        crs = trial_data.get("crs", "")
        if trial_data.get("mode") != "planar" and table_policy == "ask" and not self._confirm_table_replace():
            return False
        if trial_data.get("mode") == "planar":
            source = QgsCoordinateReferenceSystem(crs)
            if not source.isValid():
                source = self._require_model_crs()
            if not self._show_planar_trial(p, source, table_policy):
                return False
            self.st_radio_planar.setChecked(True)
        self.st_model_name.setCurrentText(str(trial_data.get("model_name", "hypothesis")))
        self.st_contour_interval.setValue(float(trial_data.get("contour_interval", 10.0)))
        self.st_declination.setValue(float(trial_data.get("declination_west_deg", 0.0)))
        if trial_data.get("mode") != "planar":
            self.st_radio_curved.setChecked(True)
            self._fill_table(_table_rows(p), QgsCoordinateReferenceSystem(crs))
            if trial_data.get("mode") == "boundary":
                self._restore_boundary_choice(
                    p.get("target_boundary"),
                    p.get("attitude_labels"),
                    p.get("smoothness"),
                    p.get("suppress_outliers", True),
                    p.get("integration"),
                )
        return True

    def _confirm_table_replace(self):
        """True when the table is empty or the person agrees to replace it with the trial's outcrops."""
        if self._data_row_count() == 0:
            return True
        answer = QMessageBox.question(
            self, "露頭テーブルの置き換え",
            "試行の露頭で、いま入力中の露頭テーブルを置き換えます。よろしいですか？",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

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
