# -*- coding: utf-8 -*-
"""Field-work behaviour of the dock: keeping, showing and pasting outcrop input."""

import json

from qgis.core import QgsProject
from qgis.gui import QgsMapCanvas, QgsVertexMarker
from qgis.PyQt.QtCore import QEvent, Qt
from qgis.PyQt.QtGui import QColor, QKeySequence
from qgis.PyQt.QtWidgets import QApplication, QTableWidgetItem

from ..core.coordinates import parse_latlon

SCOPE, KEY = "geol_route_mapper", "inputs"
MIN_ROWS = 3
LARGE_DEM_CELLS = 25_000_000


def parse_rows(text):
    """Cells of text pasted from a spreadsheet or CSV; header lines are skipped."""
    rows = []
    for line in text.splitlines():
        if not any(char.isdigit() for char in line):
            continue
        separator = "\t" if "\t" in line else ","
        rows.append([cell.strip() for cell in line.split(separator)])
    return rows


class FieldInputMixin:
    """Methods mixed into the dock widget."""

    def _setup_field_inputs(self):
        self._restoring = False
        self._markers = []
        project = QgsProject.instance()
        project.writeProject.connect(self._save_inputs)
        project.readProject.connect(self._on_project_read)
        project.cleared.connect(self._reset_inputs)
        self.cv_table.installEventFilter(self)
        for signal in (
            self.cv_table.itemChanged,
            self.pl_lat.textChanged,
            self.pl_lon.textChanged,
            self.pl_x0.valueChanged,
            self.pl_y0.valueChanged,
            self.pl_z0.valueChanged,
            self.pl_strike.valueChanged,
            self.pl_dip.valueChanged,
            self.st_radio_planar.toggled,
            self.st_coord_mode.currentIndexChanged,
            self.st_declination.valueChanged,
            self.st_model_name.currentTextChanged,
        ):
            signal.connect(self._on_input_edited)
        self.dem_combo.layerChanged.connect(self._update_run_status)
        self.rg_range.changed.connect(self._update_run_status)
        self.visibilityChanged.connect(self._refresh_markers)
        self._restore_inputs()
        self._update_run_status()

    def _on_input_edited(self, *_):
        if self._restoring:
            return
        QgsProject.instance().setDirty(True)
        self._refresh_markers()
        self._update_run_status()

    # -- keep the input with the project --------------------------------
    def _input_state(self):
        return {
            "dem": self.dem_combo.currentLayer().id() if self.dem_combo.currentLayer() else "",
            "model": self.st_model_name.currentText(),
            "interval": self.st_contour_interval.value(),
            "coord_mode": self._coord_mode,
            "planar": self.st_radio_planar.isChecked(),
            "texts": [self.pl_attitude.text(), self.pl_lat.text(), self.pl_lon.text()],
            "numbers": [
                spin.value()
                for spin in (self.pl_x0, self.pl_y0, self.pl_z0, self.pl_strike, self.pl_dip)
            ],
            "method": self.cv_method_combo.currentData(),
            "alpha": self.cv_alpha.value(),
            "sigma": self.cv_sigma.value(),
            "declination_west": self.st_declination.value(),
            "line_preset": self.bm_line_preset.currentText(),
            "line_transparency": self.bm_line_opacity.value(),
            "table": [
                [self._cell(r, c) for c in range(5)]
                for r in range(self.cv_table.rowCount())
            ],
        }

    def _save_inputs(self, *_):
        QgsProject.instance().writeEntry(
            SCOPE, KEY, json.dumps(self._input_state(), ensure_ascii=False)
        )

    def _on_project_read(self, *_):
        # Never carry one project's outcrops into another.
        self._reset_inputs()
        self._restore_inputs()

    def _reset_inputs(self, *_):
        self._restoring = True
        try:
            for edit in (self.pl_attitude, self.pl_lat, self.pl_lon):
                edit.clear()
            for spin in (self.pl_x0, self.pl_y0, self.pl_z0, self.pl_strike):
                spin.setValue(0.0)
            self.pl_dip.setValue(30.0)
            self.st_declination.setValue(0.0)
            self.cv_table.clearContents()
            self.cv_table.setRowCount(MIN_ROWS)
        finally:
            self._restoring = False
        self._refresh_markers()
        self._update_run_status()

    def _restore_inputs(self):
        stored, found = QgsProject.instance().readEntry(SCOPE, KEY, "")
        if not (found and stored):
            return
        state = json.loads(stored)
        self._restoring = True
        try:
            layer = QgsProject.instance().mapLayer(state.get("dem", ""))
            if layer is not None:
                self.dem_combo.setLayer(layer)
            self.st_model_name.setCurrentText(state["model"])
            self.st_contour_interval.setValue(state["interval"])
            # The stored values are already in the stored mode: do not convert.
            self.st_coord_mode.blockSignals(True)
            self.st_coord_mode.setCurrentIndex(
                self.st_coord_mode.findData(state["coord_mode"])
            )
            self.st_coord_mode.blockSignals(False)
            self._coord_mode = state["coord_mode"]
            self._update_coord_widgets()
            (self.st_radio_planar if state["planar"] else self.st_radio_curved).setChecked(True)
            for edit, text in zip((self.pl_attitude, self.pl_lat, self.pl_lon), state["texts"]):
                edit.setText(text)
            spins = (self.pl_x0, self.pl_y0, self.pl_z0, self.pl_strike, self.pl_dip)
            for spin, value in zip(spins, state["numbers"]):
                spin.setValue(value)
            self.cv_method_combo.setCurrentIndex(
                max(0, self.cv_method_combo.findData(state["method"]))
            )
            self.cv_alpha.setValue(state["alpha"])
            self.cv_sigma.setValue(state["sigma"])
            self.st_declination.setValue(state["declination_west"])
            if "line_transparency" in state:
                self.bm_line_preset.setCurrentText(state["line_preset"])
                self.bm_line_opacity.setValue(state["line_transparency"])
            self.cv_table.clearContents()
            self.cv_table.setRowCount(max(MIN_ROWS, len(state["table"])))
            for r, row in enumerate(state["table"]):
                for c, text in enumerate(row):
                    if text:
                        self.cv_table.setItem(r, c, QTableWidgetItem(text))
        finally:
            self._restoring = False
        self._refresh_markers()
        self._update_run_status()

    # -- paste and clear -------------------------------------------------
    def eventFilter(self, watched, event):
        if (
            watched is self.cv_table
            and event.type() == QEvent.KeyPress
            and event.matches(QKeySequence.Paste)
        ):
            self._paste_rows(QApplication.clipboard().text())
            return True
        return super().eventFilter(watched, event)

    def _paste_rows(self, text):
        top = max(0, self.cv_table.currentRow())
        left = max(0, self.cv_table.currentColumn())
        for r, cells in enumerate(parse_rows(text), start=top):
            if r >= self.cv_table.rowCount():
                self.cv_table.insertRow(r)
            for c, value in enumerate(cells[: 5 - left], start=left):
                self.cv_table.setItem(r, c, QTableWidgetItem(value))

    def _clear_table(self):
        self.cv_table.clearContents()
        self.cv_table.setRowCount(MIN_ROWS)
        self._on_input_edited()

    # -- show the outcrops being entered ----------------------------------
    def _entered_points(self):
        """``(x, y)`` in the model CRS for every outcrop that can be read."""
        crs = self._model_crs()
        if crs is None:
            return []
        if self.st_radio_planar.isChecked():
            pairs = [
                (self.pl_lat.text(), self.pl_lon.text())
                if self._coord_mode == "latlon"
                else (self.pl_x0.value() or "", self.pl_y0.value() or "")
            ]
        else:
            pairs = [(self._cell(r, 0), self._cell(r, 1)) for r in range(self.cv_table.rowCount())]
        points = []
        for first, second in pairs:
            if not (str(first).strip() and str(second).strip()):
                continue
            try:
                if self._coord_mode == "latlon":
                    points.append(self._latlon_to_xy(*parse_latlon(first, second), crs))
                else:
                    points.append((float(first), float(second)))
            except ValueError:
                continue  # half-typed values are not an error here
        return points

    def _clear_markers(self):
        canvas = self.iface.mapCanvas()
        for marker in self._markers:
            canvas.scene().removeItem(marker)
        self._markers = []

    def _refresh_markers(self, *_):
        canvas = self.iface.mapCanvas()
        if not isinstance(canvas, QgsMapCanvas):
            return
        self._clear_markers()
        if not self.isVisible():
            return
        from qgis.core import QgsCoordinateTransform, QgsPointXY

        crs = self._model_crs()
        points = self._entered_points()
        if not points:
            return
        transform = QgsCoordinateTransform(
            crs, canvas.mapSettings().destinationCrs(), QgsProject.instance()
        )
        for x, y in points:
            marker = QgsVertexMarker(canvas)
            marker.setCenter(transform.transform(QgsPointXY(x, y)))
            marker.setIconType(QgsVertexMarker.ICON_CIRCLE)
            marker.setIconSize(10)
            marker.setPenWidth(2)
            marker.setColor(QColor(Qt.black))
            self._markers.append(marker)

    # -- what the run button will do --------------------------------------
    def _update_run_status(self, *_):
        parts = ["範囲: " + ("全域" if self._extent is None else "指定あり")]
        if self.st_radio_planar.isChecked() and self._line_xy is not None:
            parts.append("走向線を使用")
        west = self.st_declination.value()
        parts.append(f"偏角: 西 {west:.1f}°" if west else "偏角: 補正なし")
        dem = self.dem_combo.currentLayer()
        if dem is not None and self._extent is None:
            cells = dem.width() * dem.height()
            if cells > LARGE_DEM_CELLS:
                parts.append(f"{cells / 1e6:.0f} 百万セル。範囲を指定すると速くなります")
        points = self._entered_points() if self.st_radio_planar.isChecked() else []
        if self.st_radio_planar.isChecked() and self._line_xy is None:
            if self._coord_mode == "latlon" and points:
                parts.insert(0, f"露頭: {self.pl_lat.text()}, {self.pl_lon.text()}")
            elif not points:
                parts.insert(0, "露頭: 未入力")
        self.st_status.setText(" / ".join(parts))
