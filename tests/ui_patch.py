# -*- coding: utf-8 -*-
"""Patch a name in every dock module that uses it (the dock is split by tab)."""

import contextlib
import importlib
from unittest.mock import MagicMock, patch

_MODULES = (
    "main_dock",
    "tab_basemap",
    "tab_model",
    "tab_export",
    "data_import_box",
    "outcrop_table",
    "outcrop_picker",
    "planar_reference",
    "stratigraphy_panel",
    "composition_panel",
)


@contextlib.contextmanager
def patch_ui(name, value=None):
    value = MagicMock() if value is None else value
    with contextlib.ExitStack() as stack:
        found = False
        for module_name in _MODULES:
            module = importlib.import_module(f"geol_route_mapper.ui.{module_name}")
            if hasattr(module, name):
                stack.enter_context(patch.object(module, name, value))
                found = True
        if not found:
            raise AttributeError(f"no dock module has {name}")
        yield value
