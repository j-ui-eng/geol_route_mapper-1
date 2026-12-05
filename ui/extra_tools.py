# -*- coding: utf-8 -*-
"""Dock features around the model run: comparison, plane fit, export choices,
import preview, section line, progress and error highlighting.
"""

import inspect
import json
import math
import re
import tempfile
import threading

from qgis.PyQt.QtCore import QEventLoop, Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import QgsMapCanvas, QgsRubberBand

from ..core import trial_groups
from ..core.azimuth import azimuth_correction, corrected_params
from ..core.gempy_export import write_gempy_csv
from ..core.outcrop_points import trial_outcrops
from ..core.plane_fit import draw_stereonet, fit_plane
from ..core.utils import log_error, notify_user

TRIAL_KEY = "geol_route_mapper/trial"
LABEL_KEY = "geol_route_mapper/label"
COMPARE_COLORS = ("#D32F2F", "#1565C0", "#2E7D32", "#EF6C00", "#6A1B9A", "#00838F")
BOUNDARY_PREFIX = "Geologic_Boundary_"
_ERROR_ROW = re.compile(r"露頭テーブル (\d+) 行目")
ERROR_FIELD_STYLE = "border: 1.5px solid #D32F2F;"
_ERROR_FIELD_STYLE = ERROR_FIELD_STYLE
_ERROR_WIDGET_RULES = (
    (re.compile(r"入力DEMを選択"), ("dem_combo",)),
    (re.compile(r"基準露頭の緯度・経度"), ("pl_lat", "pl_lon")),
    (re.compile(r"下限が上限を超えています"), ("rg_min", "rg_max")),
    (
        re.compile(
            r"露頭を入力|露頭が 1 点以上|3 点以上の位置|走向・傾斜のある露頭をちょうど 2 点|2 露頭の位置が同じ"
        ),
        ("cv_table",),
    ),
)


class CancelledError(RuntimeError):
    """The user stopped a running calculation."""


def run_with_progress(function, message, parent=None, delay_ms=600):
    """Run ``function()`` (or ``function(report)``) in a worker thread.

    ``function`` must only touch files and arrays, never Qt or QGIS objects.
    When ``function`` accepts one argument, it receives ``report(percent, text=None)``
    which updates the progress bar (0..100) and raises ``CancelledError`` if
    the user cancels. Cancelling discards the result; the thread finishes or
    stops at the next ``report`` call.
    """
    outcome = {}
    cancel_event = threading.Event()
    progress_state = {"percent": None, "message": message}
    accepts_report = len(inspect.signature(function).parameters) >= 1

    def report(percent=None, text=None):
        if cancel_event.is_set():
            raise CancelledError("計算を中止しました。")
        if percent is not None:
            progress_state["percent"] = max(0, min(100, int(percent)))
        if text is not None:
            progress_state["message"] = str(text)

    def work():
        try:
            outcome["value"] = function(report) if accepts_report else function()
        except BaseException as exc:  # passed to the caller
            outcome["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(delay_ms / 1000.0)
    if thread.is_alive():
        dialog = QProgressDialog(message, "中止", 0, 0, parent)
        dialog.setWindowTitle("GeolRouteMapper")
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.show()
        loop = QEventLoop()
        timer = QTimer()
        last_shown = {"percent": None, "message": message}

        def tick():
            pct = progress_state["percent"]
            if pct is not None and pct != last_shown["percent"]:
                if dialog.maximum() == 0:
                    dialog.setRange(0, 100)
                dialog.setValue(pct)
                last_shown["percent"] = pct
            text = progress_state["message"]
            if text != last_shown["message"]:
                dialog.setLabelText(text)
                last_shown["message"] = text
            if not thread.is_alive() or dialog.wasCanceled():
                loop.quit()

        timer.timeout.connect(tick)
        timer.start(100)
        loop.exec_()
        timer.stop()
        cancelled = dialog.wasCanceled() and thread.is_alive()
        if cancelled:
            cancel_event.set()
        dialog.close()
        if cancelled:
            raise CancelledError("計算を中止しました。")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


class ExtraToolsMixin:
    """Methods mixed into the dock widget."""

    # -- export layer choice ----------------------------------------------
    def _export_candidates(self):
        root = QgsProject.instance().layerTreeRoot()
        return [
            node.layer()
            for node in root.findLayers()
            if node.isVisible() and isinstance(node.layer(), QgsVectorLayer)
        ]

    def _export_layers(self):
        """Visible vector layers that were not unticked."""
        return [layer for layer in self._export_candidates() if layer.id() not in self._export_skip]

    def _choose_export_layers(self):
        layers = self._export_candidates()
        dialog = QDialog(self)
        dialog.setWindowTitle("出力するレイヤ")
        column = QVBoxLayout(dialog)
        column.addWidget(QLabel("表示中のベクタレイヤから、出力するものを選びます。", dialog))
        listing = QListWidget(dialog)
        for layer in layers:
            item = QListWidgetItem(layer.name(), listing)
            item.setData(Qt.UserRole, layer.id())
            item.setCheckState(Qt.Unchecked if layer.id() in self._export_skip else Qt.Checked)
        column.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        column.addWidget(buttons)
        if dialog.exec_() != QDialog.Accepted:
            return
        self._export_skip = {
            listing.item(i).data(Qt.UserRole)
            for i in range(listing.count())
            if listing.item(i).checkState() != Qt.Checked
        }

    # -- GemPy export ------------------------------------------------------
    def _entered_outcrops(self):
        """``(x, y, z, strike, dip)`` from the inputs, with grid strikes."""
        if self.st_radio_planar.isChecked():
            x, y = self._planar_origin()
            mode, params = "planar", {
                "x0": x, "y0": y, "z0": self.pl_z0.value(),
                "strike_deg": self.pl_strike.value(), "dip_deg": self.pl_dip.value(),
            }
        else:
            points, attitudes = self._read_curved_rows()
            if not points:
                raise ValueError("露頭を入力してください。")
            x, y = points[0][:2]
            mode, params = "curved", {"control_points": points, "outcrop_attitudes": attitudes}
        correction = azimuth_correction(self.st_declination.value(), x, y, self._require_model_crs())
        return trial_outcrops({"mode": mode, "params": corrected_params(mode, params, correction)})

    def _on_export_gempy(self):
        folder = self.ex_geojson_dir.text().strip()
        if not folder:
            notify_user(self.iface, "GeolRouteMapper", "出力先フォルダを指定してください。")
            return
        name, ok = QInputDialog.getText(
            self, "GemPy 用の出力", "地層名:", text=self.st_model_name.currentText()
        )
        if not ok:
            return
        try:
            crs = self._require_model_crs()
            stem = re.sub(r"[^\w\-]+", "_", name.strip()) or "gempy"
            _, _, measured = write_gempy_csv(self._entered_outcrops(), folder, name, stem)
        except FileExistsError:
            notify_user(
                self.iface, "GeolRouteMapper",
                "同じ地層名のファイルがあります。地層名か出力先を変えてください。", level=Qgis.Warning,
            )
            return
        except (ValueError, OSError) as exc:
            notify_user(self.iface, "GeolRouteMapper", f"GemPy 出力: {exc}", level=Qgis.Warning)
            return
        notify_user(
            self.iface, "GeolRouteMapper",
            f"GemPy 用の CSV を出力しました（方位は座標北基準の傾斜方向、{crs.authid() or 'DEM の座標系'}、"
            f"姿勢 {measured} 件）。逆転層の polarity は手で直してください。",
            level=Qgis.Success, duration=8,
        )

    # -- best-fit plane and stereonet --------------------------------------
    def _on_fit_plane(self):
        try:
            points, attitudes = self._read_curved_rows()
            result = fit_plane(points) if len(points) >= 3 else None
            if result is None and not attitudes:
                raise ValueError("3 点以上の位置と標高か、走向・傾斜を入力してください。")
        except ValueError as exc:
            notify_user(self.iface, "GeolRouteMapper", f"面の計算: {exc}", level=Qgis.Warning)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("点から面を求める / ステレオネット")
        dialog.resize(520, 560)
        column = QVBoxLayout(dialog)
        text = "3 点未満のため、面は計算していません。"
        if result is not None:
            text = (
                f"{len(points)} 点に合う面: 走向 {result['strike']:.1f}°（座標北、右手則）、"
                f"傾斜 {result['dip']:.1f}°、面からのずれ RMS {result['rms']:.1f} m。"
            )
            if result["planarity"] < 0.1:
                text += " 点が直線に近いため、傾きは信頼できません。"
            text += " 同じ地層面の上の点であることが前提です。"
        label = QLabel(text, dialog)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        column.addWidget(label)
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            # Entered strikes are shown on grid north, like the fitted plane.
            x, y = points[0][:2]
            correction = azimuth_correction(
                self.st_declination.value(), x, y, self._require_model_crs()
            )
            figure = Figure(figsize=(4.5, 4.5), tight_layout=True)
            draw_stereonet(
                figure.add_subplot(111),
                [((a[3] + correction) % 360.0, a[4]) for a in attitudes],
                None if result is None else (result["strike"], result["dip"]),
            )
            column.addWidget(FigureCanvasQTAgg(figure), 1)
            column.addWidget(QLabel("等面積、下半球。黒: 入力した姿勢と極。赤の破線: 点から求めた面。", dialog))
        except Exception as exc:  # matplotlib missing or broken
            log_error("Stereonet failed", exc)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        column.addWidget(buttons)
        dialog.show()
        self._fit_dialog = dialog

    # -- preview before import ---------------------------------------------
    def _confirm_import(self, outcrops, skipped, source_crs, fields):
        """Show the converted values; True to fill the table with them."""
        dialog = QDialog(self)
        dialog.setWindowTitle("読み込みの確認")
        dialog.resize(560, 420)
        column = QVBoxLayout(dialog)
        used = "、".join(
            f"{label}={fields[key]}"
            for key, label in (("elevation", "標高"), ("strike", "走向"), ("dip", "傾斜"), ("attitude", "姿勢"))
            if fields.get(key)
        )
        note = QLabel(
            f"使うフィールド: {used or 'なし'}（標高が空なら DEM から取得）\n"
            f"読み込む {len(outcrops)} 点、除外 {len(skipped)} 点。走向は右手則に変換した値です。",
            dialog,
        )
        note.setWordWrap(True)
        column.addWidget(note)
        table = QTableWidget(len(outcrops), 5, dialog)
        table.setHorizontalHeaderLabels(["X", "Y", "標高", "走向", "傾斜"])
        for r, row in enumerate(outcrops):
            for c, value in enumerate(row[:5]):
                table.setItem(r, c, QTableWidgetItem(f"{value:.1f}"))
        column.addWidget(table)
        if skipped:
            listing = QListWidget(dialog)
            listing.addItems(skipped)
            column.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        column.addWidget(buttons)
        return dialog.exec_() == QDialog.Accepted

    # -- hypothesis comparison ---------------------------------------------
    def _selected_trials(self):
        names = []
        for item in self.st_hyp_tree.selectedItems():
            kind, name = item.data(0, Qt.UserRole)
            if kind == "trial":
                names.append(name)
        return names

    def _paint_boundary(self, group, color):
        for node in group.findLayers():
            layer = node.layer()
            if layer is None or not layer.name().startswith(BOUNDARY_PREFIX):
                continue
            renderer = layer.renderer()
            symbols = (
                [rule.symbol() for rule in renderer.rootRule().children()]
                if hasattr(renderer, "rootRule")
                else [renderer.symbol()] if hasattr(renderer, "symbol") else []
            )
            for symbol in symbols:
                if symbol is not None:
                    symbol.setColor(QColor(color))
            layer.triggerRepaint()
            self.iface.layerTreeView().refreshLayerSymbology(layer.id())

    def _restore_boundary_colors(self):
        for name in list(self._painted):
            group = self._trial_group(name)
            if group is not None:
                self._paint_boundary(group, COMPARE_COLORS[0])
        self._painted = set()

    def _on_compare_hypotheses(self):
        names = self._selected_trials()
        if len(names) < 2:
            notify_user(
                self.iface, "GeolRouteMapper",
                "一覧で試行を 2 件以上選んでください（Ctrl を押しながらクリック）。", level=Qgis.Warning,
            )
            return
        self._restore_boundary_colors()
        legend = []
        root = QgsProject.instance().layerTreeRoot()
        for trials in trial_groups.list_trials(root).values():
            for group in trials:
                shown = group.name() in names
                group.setItemVisibilityChecked(shown)
                if shown:
                    color = COMPARE_COLORS[len(legend) % len(COMPARE_COLORS)]
                    self._paint_boundary(group, color)
                    self._painted.add(group.name())
                    legend.append(f'<span style="color:{color}">■</span> {group.name()}')
                    if group.parent() is not None:
                        group.parent().setItemVisibilityChecked(True)
        self.st_compare_legend.setText("<br>".join(legend))

    def _end_comparison(self):
        if self._painted:
            self._restore_boundary_colors()
        self.st_compare_legend.setText("")

    def _on_label_hypothesis(self):
        names = self._selected_trials()
        group = self._trial_group(names[0]) if names else None
        if group is None:
            notify_user(self.iface, "GeolRouteMapper", "名前を付ける試行を選んでください。")
            return
        label, ok = QInputDialog.getText(
            self, "試行の名前", "一覧に表示する名前（空で消去）:",
            text=str(group.customProperty(LABEL_KEY, "")),
        )
        if ok:
            group.setCustomProperty(LABEL_KEY, label.strip())
            self.sync_hypothesis_groups()

    def _on_recall_hypothesis(self):
        """Put a trial's settings back into the inputs, to make a variant."""
        names = self._selected_trials()
        group = self._trial_group(names[0]) if names else None
        stored = "" if group is None else str(group.customProperty(TRIAL_KEY, ""))
        if not stored:
            notify_user(
                self.iface, "GeolRouteMapper",
                "設定が保存された試行を選んでください（以前の版の試行は JSON から再描画してください）。",
                level=Qgis.Warning,
            )
            return
        try:
            self._apply_trial_data_to_ui(json.loads(stored))
        except Exception as exc:
            log_error("Recall of trial failed", exc)
            notify_user(self.iface, "GeolRouteMapper", f"呼び出しエラー: {exc}", level=Qgis.Critical)

    # -- error highlighting ------------------------------------------------
    def _clear_error_highlight(self):
        """Remove any previously applied error styling."""
        for widget in getattr(self, "_highlighted_widgets", ()):
            widget.setStyleSheet("")
        self._highlighted_widgets = []

    def _mark_error_widgets(self, *widgets):
        """Highlight the given widgets and focus the first one."""
        self._clear_error_highlight()
        valid = [w for w in widgets if w is not None]
        for widget in valid:
            widget.setStyleSheet(_ERROR_FIELD_STYLE)
        self._highlighted_widgets = valid
        if valid:
            valid[0].setFocus()

    def _highlight_error(self, message):
        """Highlight the outcrop row or input field named in an error message."""
        text = str(message)
        match = _ERROR_ROW.search(text)
        if match:
            self._clear_error_highlight()
            row = int(match.group(1)) - 1
            self.cv_table.selectRow(row)
            item = self.cv_table.item(row, 0)
            if item is not None:
                self.cv_table.scrollToItem(item)
            self.cv_table.setFocus()
            return
        for pattern, attrs in _ERROR_WIDGET_RULES:
            if pattern.search(text):
                self._mark_error_widgets(*(getattr(self, a, None) for a in attrs))
                return
        if re.search(r"解釈できません|走向|傾斜", text):
            radio = getattr(self, "st_radio_planar", None)
            attitude = getattr(self, "pl_attitude", None)
            if radio is not None and radio.isChecked() and attitude is not None and attitude.text().strip():
                self._mark_error_widgets(attitude)

    # -- lines and rectangles kept on the map ------------------------------
    def _band(self, attribute, geometry_type, color):
        canvas = self.iface.mapCanvas()
        if not isinstance(canvas, QgsMapCanvas):
            return None
        band = getattr(self, attribute, None)
        if band is None:
            band = QgsRubberBand(canvas, geometry_type)
            band.setColor(QColor(color))
            band.setFillColor(QColor(0, 0, 0, 0))
            band.setWidth(2)
            setattr(self, attribute, band)
        band.reset(geometry_type)
        return band

    def _to_canvas(self, authid):
        return QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(authid),
            self.iface.mapCanvas().mapSettings().destinationCrs(),
            QgsProject.instance(),
        )

    def _show_section_line(self, vertices, authid):
        band = self._band("_section_band", QgsWkbTypes.LineGeometry, "#000000")
        if band is None or not vertices or not authid:
            return
        transform = self._to_canvas(authid)
        for x, y in vertices:
            band.addPoint(transform.transform(QgsPointXY(x, y)))

    def _show_range_band(self, *_):
        band = self._band("_range_band", QgsWkbTypes.PolygonGeometry, "#7B1FA2")
        if band is None or self._extent is None or not self.isVisible():
            return
        rect, authid = self._extent
        rect = self._to_canvas(authid).transformBoundingBox(rect)
        for x, y in (
            (rect.xMinimum(), rect.yMinimum()), (rect.xMaximum(), rect.yMinimum()),
            (rect.xMaximum(), rect.yMaximum()), (rect.xMinimum(), rect.yMaximum()),
        ):
            band.addPoint(QgsPointXY(x, y))

    def _clear_bands(self):
        for attribute, geometry_type in (
            ("_section_band", QgsWkbTypes.LineGeometry),
            ("_range_band", QgsWkbTypes.PolygonGeometry),
        ):
            band = getattr(self, attribute, None)
            if band is not None:
                band.reset(geometry_type)

    # -- preview of the two-outcrop curve ----------------------------------
    def _on_preview_curve(self):
        """Section through the two outcrops for the current method and settings."""
        from ..core.busk import busk_surface
        from ..core.interpolation import two_point_surface

        method = self.cv_method_combo.currentData()
        try:
            outcrops = self._entered_outcrops()
            if len(outcrops) != 2 or any(o[3] is None for o in outcrops):
                raise ValueError("走向・傾斜のある露頭をちょうど 2 点入力してください。")
            a, b = outcrops
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if not length:
                raise ValueError("2 露頭の位置が同じです。")
            import numpy as np
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            t = np.linspace(-0.25, 1.25, 300)
            xs, ys = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
            if method == "busk_arc":
                curves = [("円弧法", busk_surface(xs, ys, outcrops))]
            elif method == "hermite_rbf":
                from ..core.interpolation import fit_hermite_rbf

                surface = fit_hermite_rbf(outcrops, self.cv_sigma.value(), 1.0e-8)
                curves = [(f"σ={self.cv_sigma.value():.2f}", surface(xs, ys))]
            else:
                alphas = sorted({0.1, round(self.cv_alpha.value(), 3), 0.6})
                curves = [
                    (f"α={alpha:g}", two_point_surface(xs, ys, outcrops, alpha)) for alpha in alphas
                ]
        except Exception as exc:
            notify_user(self.iface, "GeolRouteMapper", f"曲線の確認: {exc}", level=Qgis.Warning)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("2 露頭を結ぶ断面の形")
        dialog.resize(640, 420)
        column = QVBoxLayout(dialog)
        figure = Figure(figsize=(6.0, 3.6), tight_layout=True)
        axes = figure.add_subplot(111)
        for name, values in curves:
            axes.plot(t * length, values, label=name)
        axes.plot([0, length], [a[2], b[2]], "ko")
        axes.set_xlabel("distance from outcrop 1 (m)")
        axes.set_ylabel("elevation (m)")
        axes.legend()
        column.addWidget(FigureCanvasQTAgg(figure))
        dialog.show()
        self._preview_dialog = dialog
