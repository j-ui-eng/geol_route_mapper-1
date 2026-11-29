# -*- coding: utf-8 -*-
"""Dialog showing a stratum/terrain cross-section profile with CSV export."""

import os

from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)
from qgis.core import Qgis

from ..core.profile_plot import draw_profile, write_profile_csv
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

    def __init__(self, profile, title="断面プロファイル", iface=None, parent=None):
        super().__init__(parent)
        self.profile = profile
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
            draw_profile(self.figure.add_subplot(111), profile, title=title)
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
