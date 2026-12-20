# -*- coding: utf-8 -*-
"""Main plugin controller for GeolRouteMapper."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction
from qgis.core import Qgis, QgsMessageLog

from .core.api import GeolRouteMapperAPI
from .core.utils import LOG_TAG
from .ui.main_dock import GeolRouteMapperDockWidget


class GeolRouteMapperPlugin:
    """QGIS Plugin implementation for GeolRouteMapper."""

    PLUGIN_NAME = "GeolRouteMapper"
    ICON_PATH = os.path.join(os.path.dirname(__file__), "icons", "icon.svg")

    def __init__(self, iface):
        """Initialize plugin with QGIS interface.

        Args:
            iface: QgisInterface instance.
        """
        self.iface = iface
        self.action = None
        self.dock_widget = None
        self.api = GeolRouteMapperAPI(self)

    def initGui(self):
        """Create menu entries, toolbar icons, and dock widget."""
        try:
            icon = QIcon(self.ICON_PATH)
            self.action = QAction(icon, self.PLUGIN_NAME, self.iface.mainWindow())
            self.action.setToolTip(
                "GeolRouteMapper: ベースマップ生成・地質構造モデリング・アプリ出力"
            )
            self.action.setCheckable(True)
            self.action.triggered.connect(self.toggle_dock)

            self.iface.addToolBarIcon(self.action)
            self.iface.addPluginToMenu(f"&{self.PLUGIN_NAME}", self.action)

            self.dock_widget = GeolRouteMapperDockWidget(
                self.iface, parent=self.iface.mainWindow()
            )
            self.dock_widget.visibilityChanged.connect(self._on_dock_visibility_changed)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock_widget)
            self.dock_widget.hide()
            # Point layers of readings show their label on hover only with "Show Map Tips" on.
            map_tips = getattr(self.iface, "actionMapTips", None)
            if map_tips is not None:
                map_tips().setChecked(True)
        except Exception as exc:
            QgsMessageLog.logMessage(
                f"Failed to initialize GeolRouteMapper GUI: {exc}",
                tag=LOG_TAG,
                level=Qgis.Critical,
            )
            raise

    def unload(self):
        """Remove plugin menu items, toolbar icons, and dock widget."""
        try:
            if self.dock_widget is not None:
                self.dock_widget._end_pick()
                self.dock_widget._clear_markers()
                self.iface.removeDockWidget(self.dock_widget)
                self.dock_widget.deleteLater()
                self.dock_widget = None
            if self.action is not None:
                self.iface.removePluginMenu(f"&{self.PLUGIN_NAME}", self.action)
                self.iface.removeToolBarIcon(self.action)
                self.action = None
        except Exception as exc:
            QgsMessageLog.logMessage(
                f"Failed to unload GeolRouteMapper: {exc}",
                tag=LOG_TAG,
                level=Qgis.Critical,
            )

    def toggle_dock(self, checked):
        """Show or hide the GeolRouteMapper dock widget."""
        if self.dock_widget is None:
            return
        if checked:
            self.dock_widget.show()
            self.dock_widget.raise_()
        else:
            self.dock_widget.hide()

    def _on_dock_visibility_changed(self, visible):
        """Sync toolbar action state with dock visibility."""
        if self.action is not None:
            self.action.blockSignals(True)
            self.action.setChecked(visible)
            self.action.blockSignals(False)
