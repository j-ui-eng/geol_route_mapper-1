# -*- coding: utf-8 -*-
"""One survey area selector above the tabs, applied to every range."""

from qgis.core import Qgis, QgsRectangle
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
)

from ..core.areas import list_areas, remove_area, save_area
from ..core.utils import crs_text, notify_user

WHOLE = "全域（DEM 全体）"
SCOPES = ("このプロジェクト", "すべてのプロジェクトで共有")


class AreaLibraryMixin:
    """Methods mixed into the dock widget."""

    def _build_area_row(self, parent):
        self._applying_area = False
        row = QHBoxLayout()
        self.area_combo = QComboBox(parent)
        self.area_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.area_combo.setMinimumContentsLength(12)
        self.area_combo.setToolTip("選んだ範囲を、ベースマップ・地層モデル・出力のすべてに使います。")
        self.area_combo.activated.connect(self._apply_area)
        add = QPushButton("登録", parent)
        add.setToolTip("開いているタブで指定した範囲（なければ地図の表示範囲）に名前を付けます。")
        add.clicked.connect(self._on_add_area)
        remove = QPushButton("削除", parent)
        remove.clicked.connect(self._on_remove_area)
        row.addWidget(self.area_combo, 1)
        row.addWidget(add)
        row.addWidget(remove)
        return row

    def _selectors(self):
        return self.bm_range, self.ex_range

    def _connect_areas(self):
        for selector in self._selectors():
            selector.changed.connect(self._on_range_edited)
        self._reload_areas()

    def _reload_areas(self, select=None):
        combo = self.area_combo
        combo.clear()
        combo.addItem(WHOLE, None)
        for name, shared, extent, authid in list_areas():
            combo.addItem(f"{name}（共有）" if shared else name, (name, shared, extent, authid))
        if select is not None:
            combo.setCurrentIndex(combo.findText(select))

    def _on_range_edited(self):
        # A range changed by hand no longer matches the named area.
        if not self._applying_area:
            self.area_combo.setCurrentIndex(-1)

    def _apply_area(self, index):
        data = self.area_combo.itemData(index)
        self._applying_area = True
        try:
            for selector in self._selectors():
                selector.set_extent(
                    None if data is None else (QgsRectangle(*data[2]), data[3])
                )
        finally:
            self._applying_area = False

    def _select_area(self, text):
        """Select and apply the area shown as ``text``; ignore unknown names."""
        index = self.area_combo.findText(text)
        if index >= 0:
            self.area_combo.setCurrentIndex(index)
            self._apply_area(index)

    def _current_extent(self):
        """The visible tab's range, else the map view, as ``(rect, authid)``."""
        selector = {0: self.bm_range, 2: self.ex_range}.get(self.tabs.currentIndex())
        selected = selector.extent if selector is not None else None
        if selected is not None:
            return selected
        canvas = self.iface.mapCanvas()
        return canvas.extent(), crs_text(canvas.mapSettings().destinationCrs())

    def add_area(self, name, extent, shared):
        rect, authid = extent
        corners = (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
        save_area(name, corners, authid, shared)
        label = f"{name}（共有）" if shared else name
        self._reload_areas()
        self._select_area(label)

    def _on_add_area(self):
        rect, authid = self._current_extent()
        if rect.isEmpty() or not authid:
            notify_user(
                self.iface, "GeolRouteMapper", "登録する範囲がありません。", level=Qgis.Warning
            )
            return
        name, accepted = QInputDialog.getText(self, "調査範囲の登録", "名前:")
        name = name.strip()
        if not (accepted and name):
            return
        scope, accepted = QInputDialog.getItem(
            self, "調査範囲の登録", "保存先:", SCOPES, 0, False
        )
        if accepted:
            self.add_area(name, (rect, authid), scope == SCOPES[1])

    def _on_remove_area(self):
        data = self.area_combo.currentData()
        if data is None:
            return
        name, shared = data[0], data[1]
        answer = QMessageBox.question(
            self,
            "調査範囲の削除",
            f"「{self.area_combo.currentText()}」を一覧から削除します。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            remove_area(name, shared)
            self._reload_areas(select=WHOLE)
            self._apply_area(0)
