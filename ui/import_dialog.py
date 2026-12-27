# -*- coding: utf-8 -*-
"""One dialog to check an import: which column is what, and how many points will come in."""

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QListWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .common import FROM_DEM
from .theme import mark_hint

NONE_TEXT = "（なし）"
ROLES = (
    ("elevation", "標高", FROM_DEM),
    ("strike", "走向（または日本式 1 列）", NONE_TEXT),
    ("dip", "傾斜", NONE_TEXT),
    ("attitude", "走向傾斜 1 列（N30E 50W、走向が未指定なら使用）", NONE_TEXT),
    ("kind", "種別", NONE_TEXT),
    ("label", "区分", NONE_TEXT),
)
PREVIEW_ROWS = 8


class ImportDialog(QDialog):
    """Pick the columns and see the result before anything reaches the table.

    ``evaluate(fields)`` returns ``(outcrops, skipped)``; it is called again whenever a
    column choice changes. After ``exec_()`` accepts, ``fields``, ``outcrops`` and
    ``skipped`` hold the confirmed result.
    """

    def __init__(self, parent, names, fields, evaluate, title="読み込みの確認"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 520)
        self._evaluate = evaluate
        self.fields, self.outcrops, self.skipped = dict(fields), [], []

        form = QFormLayout()
        self._combos = {}
        for role, label, empty in ROLES:
            combo = QComboBox(self)
            combo.addItem(empty, None)
            for name in names:
                combo.addItem(name, name)
            combo.setCurrentIndex(max(0, combo.findData(fields.get(role))))
            combo.currentIndexChanged.connect(self._refresh)
            self._combos[role] = combo
            form.addRow(f"{label}:", combo)

        self.summary = QLabel(self)
        mark_hint(self.summary)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["X", "Y", "標高", "走向", "傾斜"])
        self.table.setMaximumHeight(200)
        self.reasons = QListWidget(self)
        self.reasons.setMaximumHeight(96)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        column = QVBoxLayout(self)
        column.addLayout(form)
        column.addWidget(self.summary)
        column.addWidget(self.table)
        column.addWidget(self.reasons)
        column.addWidget(self.buttons)
        self._refresh()

    def _chosen_fields(self):
        return {role: combo.currentData() for role, combo in self._combos.items()}

    def _refresh(self, *_):
        self.fields = self._chosen_fields()
        try:
            self.outcrops, self.skipped = self._evaluate(self.fields)
            problem = ""
        except Exception as exc:  # a half-chosen mapping is not an error to log
            self.outcrops, self.skipped, problem = [], [], str(exc)
        count = len(self.outcrops)
        if problem:
            text = problem
        elif count == 0:
            text = f"読み込める点がありません（除外 {len(self.skipped)} 点）。列の割り当てを確認してください。"
        else:
            text = f"読み込む {count} 点、除外 {len(self.skipped)} 点。走向は右手則に変換した値です。"
        self.summary.setText(text)
        self.table.setRowCount(min(count, PREVIEW_ROWS))
        for r, row in enumerate(self.outcrops[:PREVIEW_ROWS]):
            for c, value in enumerate(row[:5]):
                text = "" if value is None else f"{value:.1f}"  # a boundary may have no attitude
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.reasons.clear()
        self.reasons.addItems(self.skipped[:50])
        self.reasons.setVisible(bool(self.skipped))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(count > 0)
