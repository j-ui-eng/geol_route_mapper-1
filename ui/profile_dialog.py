# -*- coding: utf-8 -*-
"""Dialog showing a stratum/terrain cross-section profile with CSV export."""

import os

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)
from qgis.core import Qgis

from ..core.profile_plot import draw_profile, write_profile_csv
from ..core.section_projection import project_outcrops
from ..core.utils import log_error, notify_user

try:  # matplotlib ships with QGIS, but guard against stripped installs
    from matplotlib.backends.backend_qtagg import (
        FigureCanvasQTAgg as FigureCanvas,
        NavigationToolbar2QT as NavigationToolbar,
    )
    from matplotlib.figure import Figure

    HAS_MATPLOTLIB = True
except Exception:  # pragma: no cover - depends on the QGIS build
    HAS_MATPLOTLIB = False


class ProfileDialog(QDialog):
    """Plot a section profile; the CSV and PNG can be saved from here."""

    def __init__(
        self, profile, title="断面プロファイル", iface=None, parent=None, outcrops=()
    ):
        super().__init__(parent)
        self.profile = profile
        self.title = title
        self.outcrops = list(outcrops)
        self.iface = iface
        self.setWindowTitle(title)
        self.resize(760, 520)

        layout = QVBoxLayout(self)
        crossings = profile.get("zero_crossings") or []
        summary = (
            f"測線長 {profile['distances'][-1]:.0f} m / 境界（ΔZ=0）との交点 {len(crossings)} 点"
        )
        layout.addWidget(QLabel(summary, self))

        self.figure = None
        if HAS_MATPLOTLIB:
            self.figure = Figure(figsize=(7.0, 4.2), tight_layout=True)
            self.canvas = FigureCanvas(self.figure)
            controls = QHBoxLayout()
            controls.addWidget(QLabel("垂直誇張:", self))
            self.exaggeration = QComboBox(self)
            for text, value in (("画面に合わせる", None), ("1 倍（実比率）", 1.0), ("2 倍", 2.0), ("5 倍", 5.0)):
                self.exaggeration.addItem(text, value)
            self.exaggeration.currentIndexChanged.connect(self._redraw)
            controls.addWidget(self.exaggeration)
            controls.addWidget(QLabel("露頭を投影する幅:", self))
            self.buffer = QDoubleSpinBox(self)
            self.buffer.setRange(0.0, 100000.0)
            self.buffer.setDecimals(0)
            self.buffer.setSingleStep(50.0)
            self.buffer.setValue(100.0)
            self.buffer.setSuffix(" m")
            self.buffer.valueChanged.connect(self._redraw)
            controls.addWidget(self.buffer)
            controls.addStretch(1)
            layout.addLayout(controls)
            self._redraw()
            layout.addWidget(NavigationToolbar(self.canvas, self))
            layout.addWidget(self.canvas, 1)
        else:
            layout.addWidget(
                QLabel("matplotlib が見つからないため、グラフは表示できません。CSV を保存してください。", self)
            )

        row = QHBoxLayout()
        csv_btn = QPushButton("CSV を保存...", self)
        csv_btn.clicked.connect(self._save_csv)
        row.addWidget(csv_btn)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

    def _redraw(self, *_):
        line = (self.profile["x"], self.profile["y"])
        projected = project_outcrops(
            self.outcrops,
            (line[0][0], line[1][0]),
            (line[0][-1], line[1][-1]),
            self.buffer.value(),
        )
        self.figure.clear()
        draw_profile(
            self.figure.add_subplot(111),
            self.profile,
            title=self.title,
            outcrops=projected,
            exaggeration=self.exaggeration.currentData(),
        )
        self.canvas.draw_idle()

    def _save_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "断面プロファイルを CSV で保存", "profile.csv", "CSV (*.csv)"
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            rows = write_profile_csv(self.profile, path)
        except OSError as exc:
            log_error("Failed to save profile CSV", exc)
            notify_user(
                self.iface,
                "GeolRouteMapper",
                f"CSV の保存に失敗しました: {exc}",
                level=Qgis.Critical,
            )
            return
        notify_user(
            self.iface,
            "GeolRouteMapper",
            f"断面プロファイル（{rows} 点）を保存しました: {os.path.basename(path)}",
            level=Qgis.Success,
            duration=5,
        )
