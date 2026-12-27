# -*- coding: utf-8 -*-
"""Plane model: the reference outcrop is a row of the outcrop table."""

from qgis.PyQt.QtWidgets import QComboBox, QMessageBox

from ..core.boundary_rows import KIND_ATTITUDE, KIND_TEXT, infer_kind
from ..core.outcrop_entry import can_be_reference
from .common import _shrinkable
from .outcrop_table import COL_DIP, COL_KIND, COL_LABEL, COL_STRIKE, VALUE_COLUMNS

NONE_TEXT = "（走向・傾斜のある行がありません）"


class PlanarReferenceMixin:
    """The "reference outcrop" choice of the plane model, and putting a plane into the table."""

    def _build_reference_combo(self, parent):
        self.pl_reference = QComboBox(parent)
        self.pl_reference.setToolTip(
            "平面を引く基準の露頭。表で「使用」が入り、走向・傾斜のある行（姿勢でも境界でも）から選びます。"
        )
        _shrinkable(self.pl_reference)
        self._refresh_reference()
        return self.pl_reference

    def _reference_candidates(self):
        """``(row_index, text)`` of each enabled row with a strike and a dip."""
        found = []
        for row in range(self.cv_table.rowCount()):
            if not (self._row_enabled(row) and self._cell(row, COL_STRIKE) and self._cell(row, COL_DIP)):
                continue
            label = self._cell(row, COL_LABEL)
            try:
                kind = KIND_TEXT.get(infer_kind(self._cell(row, COL_KIND), label), "")
            except ValueError:
                kind = ""
            found.append((row, f"{row + 1} 行目 {kind}{' ' + label if label else ''}  {self._cell(row, COL_STRIKE)}/{self._cell(row, COL_DIP)}"))
        return found

    def _refresh_reference(self, *_):
        """Follow the table: list the rows a plane can be drawn from, keeping the choice."""
        combo = self.pl_reference
        previous = combo.currentData()
        candidates = self._reference_candidates()
        combo.blockSignals(True)
        combo.clear()
        for row, text in candidates:
            combo.addItem(text, row)
        if not candidates:
            combo.addItem(NONE_TEXT, None)
        index = combo.findData(previous) if previous is not None else -1
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(False)

    def _planar_reference(self):
        """``(x, y, z, strike, dip)`` of the chosen row, or None when no row has an attitude.

        Raises:
            ValueError: A row of the table cannot be read (the message names the row).
        """
        _, _, records = self._read_table_records()
        usable = [record for record in records if can_be_reference(record)]
        if not usable:
            return None
        chosen = self.pl_reference.currentData()
        record = next((r for r in usable if r["row"] - 1 == chosen), usable[0])
        return record["x"], record["y"], record["z"], record["strike"], record["dip"]

    def _data_row_count(self):
        return sum(
            1
            for row in range(self.cv_table.rowCount())
            if any(self._cell(row, column) for column in VALUE_COLUMNS)
        )

    def _show_planar_trial(self, params, source_crs, policy):
        """Put the plane of a reloaded trial into the table as one attitude row.

        ``policy``: ``"ask"`` asks before replacing several rows (UI), ``"append"`` always
        adds a row and keeps the rest (API, never a dialog). Returns False if cancelled.
        """
        replace = True
        if self._data_row_count() > 1:
            if policy == "ask":
                replace = self._ask_replace("露頭テーブルに複数の行が入っています。試行の平面は、どう入れますか？")
                if replace is None:
                    return False
            else:
                replace = False
        first, second = self._coord_texts(float(params["x0"]), float(params["y0"]), source_crs)
        cells = {
            0: first,
            1: second,
            2: f"{float(params['z0']):.2f}",
            3: f"{float(params['strike_deg']):g}",
            4: f"{float(params['dip_deg']):g}",
            6: KIND_TEXT[KIND_ATTITUDE],
        }
        if replace:
            self._clear_table()
        row = self._append_row(cells)
        self._refresh_reference()
        self.pl_reference.setCurrentIndex(max(0, self.pl_reference.findData(row)))
        return True

    def _ask_replace(self, question):
        """True to replace the table, False to add to it, None to cancel."""
        box = QMessageBox(self)
        box.setWindowTitle("露頭テーブルの扱い")
        box.setText(question)
        replace = box.addButton("表を置き換える", QMessageBox.AcceptRole)
        append = box.addButton("末尾に追加する", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is replace:
            return True
        return False if clicked is append else None
