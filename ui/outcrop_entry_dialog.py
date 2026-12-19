# -*- coding: utf-8 -*-
"""The small dialog shown after each map click: kind, label, attitude and elevation."""

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from ..core.boundary_rows import KIND_ATTITUDE, KIND_BOUNDARY, KIND_TEXT
from ..core.outcrop_entry import build_entry, describe_attitude, unique_labels
from .theme import mark_hint, mark_status

Z_MIN, Z_MAX = -1000.0, 9000.0


class OutcropEntryDialog(QDialog):
    """Ask for one outcrop. ``entry`` holds the checked values after ``exec_()`` accepts."""

    def __init__(self, parent, memory, labels, z, where):
        super().__init__(parent)
        self.setWindowTitle("露頭を追加")
        self.entry = None
        self._z_from_dem = z is not None
        form = QFormLayout()

        self.kind = QComboBox(self)
        for key in (KIND_ATTITUDE, KIND_BOUNDARY):
            self.kind.addItem(KIND_TEXT[key], key)
        self.kind.setCurrentIndex(self.kind.findData(memory.kind))
        form.addRow("種別:", self.kind)

        self.label = QComboBox(self)
        self.label.setEditable(True)
        self.label.addItems(unique_labels(labels, memory.label))
        self.label.setCurrentText(memory.label)
        self.label.setToolTip("境界は A/B、姿勢は A のように書きます。")
        form.addRow("区分:", self.label)

        self.attitude = QLineEdit(self)
        self.attitude.setPlaceholderText("例: N30E 50W / 30/50（境界は空でも可）")
        form.addRow("走向・傾斜:", self.attitude)
        self.reading = QLabel(self)
        mark_hint(self.reading)
        form.addRow(self.reading)

        self.z = QDoubleSpinBox(self)
        self.z.setRange(Z_MIN, Z_MAX)
        self.z.setDecimals(2)
        self.z.setSuffix(" m")
        if self._z_from_dem:
            self.z.setValue(z)
            self.z.setEnabled(False)
            self.z.setToolTip("DEM のセルの値です。")
        else:
            self.z.setSpecialValueText("（入力してください）")
            self.z.setValue(Z_MIN)
        form.addRow("標高:", self.z)

        self.error = QLabel(self)
        mark_status(self.error)
        self.error.hide()
        buttons = QDialogButtonBox(self)
        add = buttons.addButton("追加", QDialogButtonBox.AcceptRole)
        add.setDefault(True)
        buttons.addButton("この点をやめる", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        column = QVBoxLayout(self)
        position = QLabel(where, self)
        mark_hint(position)
        column.addWidget(position)
        column.addLayout(form)
        column.addWidget(self.error)
        column.addWidget(buttons)

        self.attitude.textChanged.connect(self._show_reading)
        self._show_reading()
        self.attitude.setFocus()

    def _show_reading(self, *_):
        text = self.attitude.text().strip()
        if not text:
            self.reading.setText("測定値のまま保存します（計算時に偏角を補正）。")
            return
        _, message = describe_attitude(text)
        self.reading.setText(message)

    def _accept(self):
        z = self.z.value() if self._z_from_dem or self.z.value() > Z_MIN else None
        try:
            self.entry = build_entry(self.kind.currentData(), self.label.currentText(), self.attitude.text(), z)
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
