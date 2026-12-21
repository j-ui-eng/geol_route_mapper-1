# -*- coding: utf-8 -*-
"""Draw every contact of the stratigraphy at once, cut by unconformities and faults.

``plan_composition`` checks a stratigraphy and the outcrop rows without drawing anything.
``run_composition`` fits each contact with the boundary model, cuts the surfaces
(``core/surface_cutting.py``), writes the masked rasters, runs the usual contour and boundary
extraction on them, and adds one ``Composite_NN`` group to the layer tree. It opens no dialog;
the dock and the API both call it. A ``composition_NN.json`` beside the trial files records
what was done (trial files, ``trial_NN.json``, stay schema 4).
"""

import datetime
import json
import os
import re
import tempfile

import numpy as np
from qgis.core import QgsProject

from . import surface_cutting, trial_groups
from .attitude_field import check_integration, check_smoothness, side_check
from .azimuth import corrected_params
from .boundary_rows import DIP, KIND, KIND_ATTITUDE, KIND_BOUNDARY, LABEL, STRIKE, TABLE_ROW, X, Y, Z, has_attitude, normalise_rows
from .models import get_model
from .outcrop_points import create_attitude_layer
from .persistence import persist_layers, safe_stem
from .structure_modeler import (
    _read_dem_grid,
    _write_float_geotiff,
    extract_stratum_contours_and_boundary,
    load_stratum_contour_layers,
)
from .stratigraphy import CUTTING, FAULT, NONE
from .trial_style import style_fault
from .utils import log_info

COMPOSITION_SCHEMA = 1
LATTICE_MAX = 160  # surfaces are solved on at most this many nodes per side, then interpolated
OUT_NODATA = -9999.0
_FILE = re.compile(r"^composition_(\d+)\.json$", re.IGNORECASE)


# ----------------------------------------------------------------------
# Fitting
# ----------------------------------------------------------------------
class _Lattice:
    """Exact values on a coarse lattice over the DEM, bilinear in between.

    Solving a surface pixel by pixel is too slow for a real DEM; a lattice of at most
    ``LATTICE_MAX`` nodes per side matches the pixel centres exactly for a small grid.
    """

    def __init__(self, exact, extent, size):
        x0, x1, y0, y1 = extent
        self.xs, self.ys = np.linspace(x0, x1, size[0]), np.linspace(y0, y1, size[1])
        self.values = exact(*np.meshgrid(self.xs, self.ys))

    def __call__(self, x, y):
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        col = np.interp(x.ravel(), self.xs, np.arange(len(self.xs)))
        row = np.interp(y.ravel(), self.ys, np.arange(len(self.ys)))
        c0 = np.minimum(col.astype(int), len(self.xs) - 2)
        r0 = np.minimum(row.astype(int), len(self.ys) - 2)
        tc, tr = col - c0, row - r0
        v = self.values
        top = v[r0, c0] * (1 - tc) + v[r0, c0 + 1] * tc
        bottom = v[r0 + 1, c0] * (1 - tc) + v[r0 + 1, c0 + 1] * tc
        return (top * (1 - tr) + bottom * tr).reshape(x.shape)


def make_fit(smoothness, integration, grid=None):
    """``fit(label, rows, attitude_labels) -> at(x, y)`` that runs the boundary model.

    ``grid`` is ``(x, y)`` pixel-centre arrays: surfaces are then solved on a lattice over
    them. Without it every point is solved exactly (fine for a few points).
    """
    model = get_model("boundary")
    smoothness, integration = check_smoothness(smoothness), check_integration(integration)

    def fit(label, rows, labels):
        params = {
            "outcrops": rows, "target_boundary": label, "attitude_labels": list(labels),
            "smoothness": smoothness, "suppress_outliers": True, "integration": integration,
        }
        model.validate(params)

        def exact(x, y):
            z = model.surface_at(params, list(zip(np.ravel(x), np.ravel(y))))
            return np.asarray(z, dtype=float).reshape(np.shape(x))

        if grid is None:
            return exact
        gx, gy = grid
        extent = (float(np.nanmin(gx)), float(np.nanmax(gx)), float(np.nanmin(gy)), float(np.nanmax(gy)))
        return _Lattice(exact, extent, (min(gx.shape[1], LATTICE_MAX), min(gx.shape[0], LATTICE_MAX)))

    return fit


# ----------------------------------------------------------------------
# Plan
# ----------------------------------------------------------------------
def detect_reversed(strat, rows, fit):
    """Contacts whose units lie the wrong way round, found from the readings of their units.

    Every contact with two registered units is fitted whole and judged by ``side_check``
    (the younger unit must lie above). Returns ``(reversed labels, notes, fit errors)``;
    ``notes`` has ``judged`` and ``reason`` per contact, and a contact that cannot be
    fitted is in the errors (label to message) and not judged.
    """
    orders = {u["label"]: u["order"] for u in strat["units"]}
    reversed_labels, notes, errors = [], {}, {}
    for contact in strat["contacts"]:
        if contact["relation"] == NONE:
            continue
        chosen, labels = surface_cutting.contact_rows(contact, rows)
        counts = _counts(contact, rows)
        if counts["boundary_points"] == 0 or (contact["relation"] in CUTTING and counts["own_attitudes"] == 0):
            continue  # the plan names these itself
        try:
            at = fit(contact["label"], chosen, labels)
        except ValueError as exc:
            errors[contact["label"]] = str(exc)
            continue
        units = sorted(dict.fromkeys(contact["units"]), key=lambda u: orders.get(u, 0))
        if len(units) != 2 or any(u not in orders for u in units):
            continue
        check = side_check(rows, f"{units[0]}/{units[1]}", units, lambda xs, ys: at(np.asarray(xs), np.asarray(ys)))
        notes[contact["label"]] = {"judged": check["judged"], "reason": check["reason"]}
        if check["judged"] and check["upper"] != units[0]:
            reversed_labels.append(contact["label"])
    return reversed_labels, notes, errors


def _counts(contact, rows):
    label = contact["label"]
    chosen, labels = surface_cutting.contact_rows(contact, rows)
    return {
        "boundary_points": sum(1 for r in chosen if r[KIND] == KIND_BOUNDARY and r[LABEL] == label),
        "attitudes": sum(1 for r in chosen if has_attitude(r)),
        "own_attitudes": sum(1 for r in rows if has_attitude(r) and r[LABEL] == label),
    }


def _contact_entry(contact, rows, plan, fit_errors):
    entry = {
        "label": contact["label"], "relation": contact["relation"], "priority": contact["priority"],
        "units": list(contact["units"]), **_counts(contact, rows),
    }
    label = contact["label"]
    if label in plan["skipped"]:
        entry["status"] = "skipped"
    elif label in plan["excluded"]:
        entry["status"] = "excluded"
    elif label in fit_errors:
        entry["status"] = "error"
    elif entry["boundary_points"] == 0:
        entry["status"] = "no_data"
    else:
        entry["status"] = "run"
    return entry


def plan_composition(strat, rows, fit=None):
    """What a composition would do and what is wrong with it; nothing is drawn.

    Args:
        strat: the stratigraphy dict.
        rows: outcrop rows (``[x, y, z, strike, dip, kind, label, ...]``).
        fit: from ``make_fit``; with it overturned contacts are found and each contact
            is tried, so a contact the model refuses is reported here and not during the run.

    Returns a JSON-ready dict: ``ok``, ``errors`` and ``warnings`` (Japanese strings),
    ``contacts`` (one entry per contact with its counts and ``status``: ``run``,
    ``skipped``, ``excluded``, ``no_data`` or ``error``), ``cuts``, ``splits``, ``faults``,
    ``skipped``, ``excluded`` and ``side_checks``.
    """
    rows = normalise_rows(rows)
    reversed_labels, notes, fit_errors = ([], {}, {}) if fit is None else detect_reversed(strat, rows, fit)
    plan = surface_cutting.plan_cuts(strat, reversed_labels)
    contacts = [_contact_entry(c, rows, plan, fit_errors) for c in strat["contacts"]]
    errors = list(plan["errors"]) + [f"境界「{k}」を計算できません: {v}" for k, v in fit_errors.items()]
    warnings = list(plan["warnings"])
    for entry in contacts:
        label = entry["label"]
        if entry["status"] == "no_data":
            warnings.append(f"境界「{label}」の露頭（境界点）がないため、計算から除きます。")
        if entry["status"] in ("run", "no_data") and entry["relation"] in CUTTING and entry["own_attitudes"] == 0:
            errors.append(
                f"「{label}」の走向・傾斜の行が 0 件です。{label} と書いた行に走向・傾斜を入れてください"
                "（不整合・断層の面は、その境界自身の行だけで決めます）。"
            )
    if not any(e["status"] == "run" for e in contacts):
        errors.append("作図できる境界がありません。境界の露頭（境界点）と層序の登録を確認してください。")
    return {
        "ok": not errors, "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings)),
        "contacts": contacts, "cuts": plan["cuts"], "splits": plan["splits"], "faults": plan["faults"],
        "skipped": plan["skipped"], "excluded": plan["excluded"], "side_checks": notes,
    }


def grid_rows(rows, correction_deg):
    """``rows`` with every strike turned by the azimuth correction (to grid north)."""
    return normalise_rows(corrected_params("boundary", {"outcrops": normalise_rows(rows)}, correction_deg)["outcrops"])


def plan_for(strat, rows, options):
    """``(plan, grid rows)`` for the entered ``rows`` and the options of ``run_composition``."""
    corrected = grid_rows(rows, options.get("azimuth_correction_deg", 0.0))
    fit = make_fit(options["smoothness"], options["integration"])
    return plan_composition(strat, corrected, fit), corrected


# ----------------------------------------------------------------------
# Numbering and files
# ----------------------------------------------------------------------
def next_composition_index(trials_dir, group_names=()):
    """A number unused by ``composition_NN.json`` files and by ``Composite_NN`` groups."""
    names = list(group_names)
    if os.path.isdir(trials_dir):
        names += os.listdir(trials_dir)
    pattern = re.compile(r"^(?:composition_(\d+)\.json$|Composite_(\d+)$)", re.IGNORECASE)
    numbers = [int(m.group(1) or m.group(2)) for m in map(pattern.match, names) if m]
    return max(numbers, default=0) + 1


def _json_safe(value):
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} is not JSON serialisable")


def save_composition_json(record, trials_dir, index):
    """Write ``composition_NN.json`` (UTF-8 / LF) and return its path."""
    os.makedirs(trials_dir, exist_ok=True)
    path = os.path.join(trials_dir, f"composition_{int(index):02d}.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, default=_json_safe)
    log_info(f"Saved composition JSON: {path}")
    return path


# ----------------------------------------------------------------------
# Run
# ----------------------------------------------------------------------
def _terrain(dem_path):
    terrain, nodata, gt, proj, x, y = _read_dem_grid(dem_path)
    if nodata is not None:
        terrain = np.where(np.isnan(terrain) if np.isnan(nodata) else terrain == nodata, np.nan, terrain)
    return terrain, gt, proj, x, y


def _contact_layers(label, contact, result, work_dir, group_name, interval, dem_path, gt, proj):
    """Contour and boundary layers of one composed contact (empty ones are left out)."""
    stem = safe_stem(f"{label.replace('/', '-')}_{group_name}")
    stratum = np.where(result["valid"], result["stratum"], OUT_NODATA)
    stratum_path = _write_float_geotiff(os.path.join(work_dir, f"{stem}_stratum.tif"), stratum, gt, proj, OUT_NODATA)
    raw = extract_stratum_contours_and_boundary(
        dem_path, stratum_path, output_dir=work_dir, contour_interval=interval, model_name=stem, load_layers=False
    )
    layers = load_stratum_contour_layers(raw, stem)
    units = "/".join(contact["units"])
    title = label if not units or units == label else f"{label}（{units}）"
    boundary, contours = layers["boundary_layer"], layers["stratum_contours_layer"]
    found = []
    if contact["relation"] == FAULT:
        boundary.setName(f"Fault_{label}_{group_name}")
        style_fault(boundary)
        boundary.setMapTipTemplate(f"<b>断層</b>　{label}<br>長さ [% round($length) %] m")
        found.append(boundary)
    else:
        boundary.setName(f"Geologic_Boundary_{stem}")
        boundary.setMapTipTemplate(f"<b>地質境界</b>　{title}<br>長さ [% round($length) %] m")
        contours.setName(f"Stratum_Contours_{stem}")
        contours.setMapTipTemplate(f'地層等高線　{label}　標高 <b>[% "STRAT_ELEV" %]</b> m')
        found += [boundary, contours]
    return [layer for layer in found if layer.isValid() and layer.featureCount()]


def _attitude_layer(rows, corrected, crs, name):
    grid = {r[TABLE_ROW]: r for r in corrected}
    marks = [
        {"no": r[TABLE_ROW], "x": r[X], "y": r[Y], "z": r[Z], "strike": r[STRIKE], "dip": r[DIP],
         "unit": r[LABEL], "kind": r[KIND], "grid_strike": grid[r[TABLE_ROW]][STRIKE]}
        for r in rows if has_attitude(r) and r[KIND] in (KIND_ATTITUDE, KIND_BOUNDARY)
    ]
    return create_attitude_layer(marks, crs, name) if marks else None


def _ordered_layers(per_contact, strat):
    """Faults on top, then boundaries by unit order (younger first); contours under their boundary."""
    contacts = {c["label"]: c for c in strat["contacts"]}
    orders = {u["label"]: u["order"] for u in strat["units"]}

    def rank(label):
        contact = contacts[label]
        return (contact["relation"] != FAULT, min((orders.get(u, 99) for u in contact["units"]), default=99), label)

    return [layer for label in sorted(per_contact, key=rank) for layer in per_contact[label]]


def _contact_report(label, contact, result, finite):
    return {
        "label": label, "relation": contact["relation"], "blocks": result["blocks"],
        "eroded_share": round(result["eroded_share"], 4),
        "band_share": round(float(result["band"].sum()) / max(int(finite), 1), 4),
        "outside_hull_share": round(result["outside_hull_share"], 4),
        "valid_pixels": int(result["valid"].sum()),
    }


def run_composition(dem_layer, strat, rows, crs, options, folder, trials_dir, executed_by="ui", save_json=True):
    """Compose, draw and register one ``Composite_NN`` group; returns a JSON-ready dict.

    Args:
        dem_layer: a DEM layer in a projected CRS (metres).
        strat: the stratigraphy dict.
        rows: outcrop rows in the DEM's CRS, strikes as entered.
        crs: CRS text of the DEM and the rows.
        options: ``smoothness``, ``integration``, ``contour_interval``,
            ``declination_west_deg`` and ``azimuth_correction_deg``.
        folder: where the vector layers are saved; ``trials_dir``: where the JSON goes.

    Raises:
        ValueError: the plan has errors (the messages, one per line).
    """
    rows = normalise_rows(rows)
    plan, corrected = plan_for(strat, rows, options)
    if plan["errors"]:
        raise ValueError("\n".join(plan["errors"]))
    terrain, gt, proj, gx, gy = _terrain(dem_layer.source())
    fit = make_fit(options["smoothness"], options["integration"], (gx, gy))
    composed = surface_cutting.compose(terrain, gx, gy, corrected, strat, fit, reversed_labels=plan["excluded"])
    root = QgsProject.instance().layerTreeRoot()
    index = next_composition_index(trials_dir, trial_groups.all_group_names(root))
    group_name = f"Composite_{index:02d}"
    outcome = _draw(dem_layer, strat, rows, corrected, crs, options, composed, (terrain, gt, proj), group_name, folder)
    record = _record(dem_layer, strat, rows, crs, options, composed, plan, outcome, group_name, index, executed_by)
    path = save_composition_json(record, trials_dir, index) if save_json else None
    return {**outcome["summary"], "group_name": group_name, "composition_path": path, "warnings": record["warnings"]}


def _draw(dem_layer, strat, rows, corrected, crs, options, composed, raster, group_name, folder):
    terrain, gt, proj = raster
    contacts = {c["label"]: c for c in strat["contacts"]}
    work_dir = tempfile.mkdtemp(prefix="geol_comp_")
    per_contact, reports = {}, []
    for label, result in composed["contacts"].items():
        reports.append(_contact_report(label, contacts[label], result, np.isfinite(terrain).sum()))
        if not result["valid"].any():
            composed["warnings"].append(f"境界「{label}」は全域が切断されたため、線がありません。")
            continue
        per_contact[label] = _contact_layers(
            label, contacts[label], result, work_dir, group_name, options["contour_interval"],
            dem_layer.source(), gt, proj,
        )
        if not per_contact[label]:
            composed["warnings"].append(f"境界「{label}」は DEM と交わらないため、線がありません。")
    layers = _ordered_layers(per_contact, strat)
    marks = _attitude_layer(rows, corrected, crs, f"Attitudes_{group_name}")
    saved = persist_layers(([marks] if marks else []) + layers, folder, group_name)
    group = _register(group_name, saved, len(reports))
    return {"summary": {"contacts": reports, "layers": [layer.name() for layer in saved]}, "group": group}


def _register(group_name, layers, count):
    """Add the group at the top of the tree, with its layers in the given order."""
    project = QgsProject.instance()
    group = trial_groups.add_composite_group(project.layerTreeRoot(), group_name)
    for layer in layers:
        project.addMapLayer(layer, False)
        group.addLayer(layer)
    group.setCustomProperty(trial_groups.SUMMARY_KEY, f"層序モデル {count} 境界")
    return group


def _record(dem_layer, strat, rows, crs, options, composed, plan, outcome, group_name, index, executed_by):
    return {
        "schema_version": COMPOSITION_SCHEMA,
        "kind": "composition",
        "composition_index": index,
        "group_name": group_name,
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "executed_by": executed_by,
        "dem": {
            "name": dem_layer.name(), "source": dem_layer.source(), "crs": crs,
            "pixel_size_m": [abs(dem_layer.rasterUnitsPerPixelX()), abs(dem_layer.rasterUnitsPerPixelY())],
            "size_px": [dem_layer.width(), dem_layer.height()],
        },
        "stratigraphy": strat,
        "smoothness": options["smoothness"],
        "integration": options["integration"],
        "contour_interval": options["contour_interval"],
        "declination_west_deg": options.get("declination_west_deg", 0.0),
        "azimuth_correction_deg": options.get("azimuth_correction_deg", 0.0),
        "outcrops": [r[:7] for r in rows],
        "fits": [
            {k: c[k] for k in ("label", "relation", "priority", "units", "boundary_points", "attitudes", "own_attitudes", "status")}
            for c in plan["contacts"]
        ],
        "cuts": plan["cuts"], "splits": plan["splits"], "faults": plan["faults"],
        "skipped": plan["skipped"], "excluded": plan["excluded"],
        "results": outcome["summary"]["contacts"],
        "warnings": list(dict.fromkeys(plan["warnings"] + composed["warnings"])),
    }
