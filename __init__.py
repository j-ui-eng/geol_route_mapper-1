# -*- coding: utf-8 -*-
"""QGIS plugin entry point for GeolRouteMapper."""


def classFactory(iface):
    """Instantiate the GeolRouteMapper plugin.

    Args:
        iface: A QgisInterface instance provided by QGIS.

    Returns:
        GeolRouteMapperPlugin: The initialized plugin instance.
    """
    from .plugin_main import GeolRouteMapperPlugin

    return GeolRouteMapperPlugin(iface)
