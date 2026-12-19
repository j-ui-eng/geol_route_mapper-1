# -*- coding: utf-8 -*-
"""Contract every structure model follows.

A model turns the ``params`` of a trial into a stratum-elevation GeoTIFF on the DEM
grid. The UI and the trial runner only use this interface, so a new strike-and-dip
model is added by writing one subclass and registering it in ``models/__init__.py``.
"""


class StructureModel:
    id = ""  # key in the trial JSON ("mode")
    label = ""  # shown to the user
    min_points = 1

    def validate(self, params):
        """Raise ValueError (Japanese message) when ``params`` cannot be modeled."""
        raise NotImplementedError

    def build(self, dem_path, output_path, params, report=None):
        """Write the stratum raster and return its path.

        A model with notes for the person (clamped slopes, ...) appends them to
        ``report["warnings"]`` when ``report`` is given.
        """
        raise NotImplementedError

    def surface_at(self, params, points):
        """Exact surface elevation under ``(x, y, ...)`` points, or None to read the raster."""
        return None

    def diagnose(self, params):
        """Extra checks after a run: ``{"warnings": [...], "side_check": {...}}`` (may be empty)."""
        return {}

    def summary(self, params):
        """One line for the trial list."""
        raise NotImplementedError

    def anchor_xy(self, params):
        """A point of the model, used to find the grid convergence."""
        raise NotImplementedError
