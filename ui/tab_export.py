# -*- coding: utf-8 -*-
"""Tab 3: vector and MBTiles export."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QMessageBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsVectorLayer,
)
from ..core import print_layout, trial_groups
from ..core.exporter import (
    export_layers_to_vector,
    export_to_mbtiles,
)
from ..core.roads import (
    credits_of,
    write_mbtiles_attribution,
)
from ..core.utils import (
    compute_utm_crs,
    log_error,
    notify_user,
    working_crs,
)
from .common import _style_primary


class ExportTabMixin:
    def _export_entries(self):
        """``(label, layer, top-level group name)`` for every vector layer of the project."""
        entries = []
        root = QgsProject.instance().layerTreeRoot()
        for node in root.findLayers():
            layer = node.layer()
            if not isinstance(layer, QgsVectorLayer):
                continue
            parent = node.parent()
            top = parent
            while top is not None and top.parent() is not None and top.parent() is not root:
                top = top.parent()
            group = top.name() if top is not None and top is not root else ""
            entries.append((f"{group} / {layer.name()}" if group else layer.name(), layer, group))
        return entries

    def _refresh_export_list(self):
        """Rebuild the list; layers the user ticked stay ticked."""
        listing = getattr(self, "ex_layer_list", None)
        if listing is None:
            return
        ticked = {
            listing.item(i).data(Qt.UserRole)
            for i in range(listing.count())
            if listing.item(i).checkState() == Qt.Checked
        }
        listing.clear()
        for label, layer, group in self._export_entries():
            item = QListWidgetItem(label, listing)
            item.setData(Qt.UserRole, layer.id())
            item.setData(Qt.UserRole + 1, group)
            item.setCheckState(Qt.Checked if layer.id() in ticked else Qt.Unchecked)

    def _check_export_groups(self, prefixes):
        """Tick the layers of groups whose name starts with a prefix; untick the rest."""
        listing = self.ex_layer_list
        for i in range(listing.count()):
            item = listing.item(i)
            group = item.data(Qt.UserRole + 1) or ""
            item.setCheckState(
                Qt.Checked if prefixes and group.startswith(tuple(prefixes)) else Qt.Unchecked
            )

    def _export_layers(self):
        """Vector layers the user ticked in the list (never implied by visibility)."""
        self._refresh_export_list()  # no-op for the ticks; picks up new layers
        project = QgsProject.instance()
        layers = []
        for i in range(self.ex_layer_list.count()):
            item = self.ex_layer_list.item(i)
            if item.checkState() == Qt.Checked:
                layer = project.mapLayer(item.data(Qt.UserRole))
                if layer is not None:
                    layers.append(layer)
        return layers

    # ------------------------------------------------------------------
    # Tab 3: Mobile App Export (GeoJSON / FlatGeobuf & MBTiles)
    # ------------------------------------------------------------------
    def _build_export_tab(self):
        tab = QWidget()
        vbox = QVBoxLayout(tab)
        vbox.setSpacing(8)

        # Step 2: Vector batch export
        gj_box = QGroupBox("1. ベクタ出力", tab)
        gj_box.setToolTip("EPSG:4326、UTF-8、スタイル属性付きで出力します。")
        gj_layout = QVBoxLayout(gj_box)

        gj_layout.addWidget(QLabel("出力するレイヤにチェックを入れてください。", gj_box))
        self.ex_layer_list = QListWidget(gj_box)
        self.ex_layer_list.setMinimumHeight(140)
        gj_layout.addWidget(self.ex_layer_list)
        pick_row = QHBoxLayout()
        for text, prefixes in (
            ("ベースマップ", ("Basemap",)),
            ("試行", ("Trial_", "試行_", "Model_")),
        ):
            button = QPushButton(text + "を選択", gj_box)
            button.clicked.connect(
                lambda _=False, p=prefixes: self._check_export_groups(p)
            )
            pick_row.addWidget(button)
        clear_button = QPushButton("全解除", gj_box)
        clear_button.clicked.connect(lambda: self._check_export_groups(()))
        pick_row.addWidget(clear_button)
        gj_layout.addLayout(pick_row)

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

        self.ex_geojson_btn = QPushButton("チェックしたレイヤを出力", gj_box)
        _style_primary(self.ex_geojson_btn)
        self.ex_geojson_btn.clicked.connect(self._on_export_vector)
        gj_layout.addWidget(self.ex_geojson_btn)
        vbox.addWidget(gj_box)

        # Step 3: MBTiles offline package export
        mb_box = QGroupBox("2. MBTiles 出力", tab)
        mb_form = QFormLayout(mb_box)

        self.ex_range = self._make_range("出力する範囲", self.ex_mb_dem_combo, mb_box)
        self.ex_range.add_action(
            "ベースマップと同じ", lambda: self._use_basemap_extent(self.ex_range)
        )
        mb_form.addRow(self.ex_range)

        self.ex_z_min = QSpinBox(mb_box)
        self.ex_z_min.setRange(0, 22)
        self.ex_z_min.setValue(12)
        mb_form.addRow("最小ズーム (Z min):", self.ex_z_min)

        self.ex_z_max = QSpinBox(mb_box)
        self.ex_z_max.setRange(0, 22)
        self.ex_z_max.setValue(20)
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

        # Step 4: print layout
        pr_box = QGroupBox("3. 印刷レイアウト", tab)
        pr_box.setToolTip("白黒で印刷して現地で書き込むための、QGIS の印刷レイアウトを作ります。")
        pr_form = QFormLayout(pr_box)
        self.pr_paper = QComboBox(pr_box)
        self.pr_paper.addItems(list(print_layout.PAPERS))
        pr_form.addRow("用紙サイズ:", self.pr_paper)
        self.pr_orientation = QComboBox(pr_box)
        self.pr_orientation.addItem("縦", False)
        self.pr_orientation.addItem("横", True)
        pr_form.addRow("向き:", self.pr_orientation)
        self.pr_scale = QComboBox(pr_box)
        self.pr_scale.setEditable(True)
        for value in print_layout.SCALES:
            self.pr_scale.addItem(f"1:{value:,}", value)
        self.pr_scale.setCurrentIndex(1)  # 1:5,000
        pr_form.addRow("縮尺:", self.pr_scale)
        self.pr_count_label = QLabel(pr_box)
        pr_form.addRow(self.pr_count_label)
        self.pr_create_btn = QPushButton("印刷レイアウトを作成", pr_box)
        _style_primary(self.pr_create_btn)
        self.pr_create_btn.clicked.connect(self._on_create_print_layout)
        pr_form.addRow(self.pr_create_btn)
        vbox.addWidget(pr_box)
        for combo in (self.pr_paper, self.pr_orientation):
            combo.currentIndexChanged.connect(self._update_print_count)
        self.pr_scale.currentTextChanged.connect(self._update_print_count)
        self.bm_range.changed.connect(self._update_print_count)
        self.dem_combo.layerChanged.connect(self._update_print_count)
        self.iface.mapCanvas().extentsChanged.connect(self._update_print_count)
        self._update_print_count()

        self.ex_credit_reminder = QLabel(
            "出典（OSM・国土地理院・DEM）と磁気偏角を明記してください。",
            tab,
        )
        self.ex_credit_reminder.setWordWrap(True)
        vbox.addWidget(self.ex_credit_reminder)
        vbox.addStretch(1)
        return tab

    def _print_scale(self):
        """Scale denominator typed or chosen, or None if it is not a number."""
        text = self.pr_scale.currentText().replace(",", "").replace("，", "")
        text = text.split(":")[-1].strip()
        try:
            value = int(float(text))
        except ValueError:
            return None
        return value if value > 0 else None

    def _print_area(self):
        """``((xmin, ymin, xmax, ymax), crs)`` in metres to cover, or None.

        The target range if set, else the whole DEM, else the map view.
        """
        dem = self.dem_combo.currentLayer()
        canvas = self.iface.mapCanvas()
        if dem is not None and dem.isValid():
            crs = working_crs(dem)
            if self.bm_range.extent is not None:
                rect, authid = self.bm_range.extent
                source = QgsCoordinateReferenceSystem(authid)
            else:
                rect, source = dem.extent(), dem.crs()
        else:
            rect, source = canvas.extent(), canvas.mapSettings().destinationCrs()
            if not source.isValid():
                return None
            crs = source
            if source.isGeographic():
                center = rect.center()
                crs = compute_utm_crs(center.x(), center.y())
        if source != crs:
            rect = QgsCoordinateTransform(source, crs, QgsProject.instance()).transformBoundingBox(rect)
        if rect.isEmpty():
            return None
        return (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()), crs

    def _print_plan(self):
        """``(rows, cols)`` for the current choices, or None."""
        area, scale = self._print_area(), self._print_scale()
        if area is None or scale is None:
            return None
        (x0, y0, x1, y1), _ = area
        return print_layout.plan_pages(
            x1 - x0, y1 - y0, scale, self.pr_paper.currentText(), self.pr_orientation.currentData()
        )

    def _update_print_count(self, *_):
        try:
            plan = self._print_plan()
        except Exception:  # no usable range yet (no DEM, odd CRS): only the label is affected
            plan = None
        self.pr_count_label.setText(
            "予定: 範囲または縮尺を確認してください" if plan is None else print_layout.plan_text(*plan)
        )
        self.pr_create_btn.setEnabled(plan is not None)

    def _on_create_print_layout(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            area, scale = self._print_area(), self._print_scale()
            plan = self._print_plan()
            if plan is None:
                raise ValueError("対象範囲と縮尺を確認してください。")
            if print_layout.needs_confirmation(*plan):
                QApplication.restoreOverrideCursor()
                answer = QMessageBox.question(
                    self,
                    "印刷レイアウト",
                    f"{plan[0] * plan[1]} 枚になります。作成しますか？\n"
                    "縮尺を小さくするか、範囲を絞ると枚数が減ります。",
                )
                if answer != QMessageBox.Yes:
                    return
                QApplication.setOverrideCursor(Qt.WaitCursor)
            layout = print_layout.create_print_layout(
                QgsProject.instance(),
                area[0],
                area[1],
                self.pr_paper.currentText(),
                self.pr_orientation.currentData(),
                scale,
            )
            self.iface.openLayoutDesigner(layout)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"印刷レイアウト「{layout.name()}」を作成しました（{print_layout.plan_text(*plan)[4:]}）。",
                level=Qgis.Success,
            )
        except Exception as exc:
            log_error("Print layout failed", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"印刷レイアウトの作成エラー: {exc}",
                level=Qgis.Critical,
            )
        finally:
            QApplication.restoreOverrideCursor()

    def _browse_geojson_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, "ベクタ出力先フォルダを選択", self._project_dir()
        )
        if d:
            self.ex_geojson_dir.setText(d)

    def _browse_mbtiles_path(self):
        p, _ = QFileDialog.getSaveFileName(
            self, "MBTiles保存先を指定", self._project_dir(), "MBTiles (*.mbtiles)"
        )
        if p:
            self.ex_mbtiles_path.setText(p)

    def _stratum_names(self, layers):
        """Model name for each layer that belongs to a trial group."""
        wanted = {layer.id() for layer in layers}
        names = {}
        for group in trial_groups.list_trials(QgsProject.instance().layerTreeRoot()):
            model = trial_groups.model_name_of(group)
            for node in group.findLayers():
                if node.layerId() in wanted:
                    names[node.layerId()] = model or group.name()
        return names

    def _on_export_vector(self):
        out_dir = self.ex_geojson_dir.text().strip()
        if not out_dir:
            notify_user(self.iface, "GeolRouteMapper", "出力先フォルダを指定してください。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            visible_vectors = self._export_layers()
            if not visible_vectors:
                notify_user(
                    self.iface,
                    "GeolRouteMapper",
                    "出力するレイヤが選ばれていません。一覧でチェックを入れてください。",
                )
                return
            driver = self.ex_vector_format.currentText()
            paths = export_layers_to_vector(
                visible_vectors,
                out_dir,
                driver_name=driver,
                stratum_names=self._stratum_names(visible_vectors),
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
            if self.ex_range.extent is not None:
                extent, authid = self.ex_range.extent
                crs = QgsCoordinateReferenceSystem(authid)
            elif dem is not None:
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
            root = QgsProject.instance().layerTreeRoot()
            write_mbtiles_attribution(
                out_path,
                credits_of([n.layer() for n in root.findLayers() if n.isVisible() and n.layer()]),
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
