"""Logical equivalence comparison for MF6 components (Tier E normalization).

Uses Layer 1 option classifications (``logical``, ``mixed``, ``layout``,
``directive``) so cross-engine comparisons (for example, FloPy 3 vs. FloPy 4
workspaces) require logical options and data to match while ignoring output
directives and layout options that don't change what stored values mean.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

import attrs
import numpy as np
import xarray as xr
from modflow_devtools.spec import load_logical

from flopy4.mf6.component import Component
from flopy4.mf6.item_table import ItemTable
from flopy4.spec import is_reference, reference_names

__all__ = ["is_logical_option", "logical_diff"]

_IGNORED_FIELDS = frozenset(
    {"_parent", "parent", "_filename", "write_context", "workspace", "dims"}
)


@cache
def _logical_spec():
    return load_logical()


def is_logical_option(field: attrs.Attribute, component_name: str) -> bool:
    """Return True if an option must match for two components to be equivalent.

    Options labelled ``"directive"`` never need to match. Options labelled
    ``"layout"`` need to match only if they change what other stored values mean,
    as ``K22OVERK`` does for ``K22``. The logical spec marks those options with
    ``affects_values``.
    """
    spec = _logical_spec().option(component_name, field.name)
    label = spec.label if spec is not None else field.metadata.get("option_label")
    if label == "layout":
        return spec is not None and spec.affects_values
    return label != "directive"


def _materialize(value: Any) -> Any:
    if isinstance(value, xr.DataArray):
        return np.asarray(value.values)
    if hasattr(value, "compute"):
        return np.asarray(value.compute())
    if isinstance(value, ItemTable):
        return list(value)
    return value


def _diff_values(
    a: Any,
    b: Any,
    path: str,
    out: list[str],
    *,
    rtol: float,
    atol: float,
) -> None:
    a, b = _materialize(a), _materialize(b)

    if isinstance(a, Component) and isinstance(b, Component):
        _diff_components(a, b, path, out, rtol=rtol, atol=atol)
        return

    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        a_arr, b_arr = np.asarray(a), np.asarray(b)
        if a_arr.shape != b_arr.shape and (a_arr.ndim == 0 or b_arr.ndim == 0):
            a_arr, b_arr = np.broadcast_arrays(a_arr, b_arr)
        if a_arr.shape != b_arr.shape:
            out.append(f"{path}: shape {a_arr.shape} != {b_arr.shape}")
            return
        if a_arr.dtype.kind in "fc" or b_arr.dtype.kind in "fc":
            if not np.allclose(a_arr, b_arr, rtol=rtol, atol=atol, equal_nan=True):
                out.append(f"{path}: array values differ")
        elif a_arr.dtype.kind in "SUO" or b_arr.dtype.kind in "SUO":
            a_norm = [str(x).lower() for x in a_arr.ravel()]
            b_norm = [str(x).lower() for x in b_arr.ravel()]
            if a_norm != b_norm:
                out.append(f"{path}: string array values differ")
        elif not np.array_equal(a_arr, b_arr):
            out.append(f"{path}: array values differ")
        return

    if attrs.has(type(a)) and attrs.has(type(b)):
        if type(a) is not type(b):
            out.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
            return
        for f in attrs.fields(type(a)):
            if f.name in _IGNORED_FIELDS:
                continue
            _diff_values(
                getattr(a, f.name),
                getattr(b, f.name),
                f"{path}.{f.name}",
                out,
                rtol=rtol,
                atol=atol,
            )
        return

    if isinstance(a, Mapping) and isinstance(b, Mapping):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}[{k!r}]: only in {'left' if k in a else 'right'}")
            else:
                _diff_values(a[k], b[k], f"{path}[{k!r}]", out, rtol=rtol, atol=atol)
        return

    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            out.append(f"{path}: len {len(a)} != {len(b)}")
            return
        for i, (x, y) in enumerate(zip(a, b)):
            _diff_values(x, y, f"{path}[{i}]", out, rtol=rtol, atol=atol)
        return

    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return
        if not math.isclose(a, b, rel_tol=rtol, abs_tol=atol):
            out.append(f"{path}: {a!r} != {b!r}")
        return

    if isinstance(a, Path) or isinstance(b, Path):
        # Paths are layout metadata; logical equality compares component contents, not filenames.
        return

    if isinstance(a, str) and isinstance(b, str):
        if a.lower() != b.lower():
            out.append(f"{path}: {a!r} != {b!r}")
        return

    if a != b:
        out.append(f"{path}: {a!r} != {b!r}")


def _diff_components(
    a: Component,
    b: Component,
    path: str,
    out: list[str],
    *,
    rtol: float,
    atol: float,
) -> None:
    if a.dfn_name != b.dfn_name:
        out.append(f"{path}: component {a.dfn_name!r} != {b.dfn_name!r}")
        return

    for f in attrs.fields(type(a)):  # type: ignore[arg-type]
        if f.name in _IGNORED_FIELDS or f.name == "name":
            continue
        if f.metadata.get("block") == "options" and not is_logical_option(f, a.dfn_name):
            continue
        if f.metadata.get("child"):
            continue
        va, vb = getattr(a, f.name), getattr(b, f.name)
        if is_reference(f):
            va, vb = reference_names(va), reference_names(vb)
        _diff_values(va, vb, f"{path}.{f.name}", out, rtol=rtol, atol=atol)

    # Compare children by case-insensitive name, skipping output-directive children (OBS, NCF)
    def _logical_children(comp: Component) -> dict[str, Component]:
        result: dict[str, Component] = {}
        for f in attrs.fields(type(comp)):  # type: ignore[arg-type]
            if not f.metadata.get("child"):
                continue
            if f.metadata.get("block") == "options" and not is_logical_option(f, comp.dfn_name):
                continue
            val = getattr(comp, f.name, None)
            if val is None:
                continue
            for c in val if isinstance(val, list) else [val]:
                if isinstance(c, Component):
                    key = str(c.name or c.dfn_name).lower()
                    result[key] = c
        return result

    ca, cb = _logical_children(a), _logical_children(b)
    for key in sorted(set(ca) | set(cb)):
        if key not in ca or key not in cb:
            out.append(f"{path}.{key}: only in {'left' if key in ca else 'right'}")
        else:
            _diff_components(ca[key], cb[key], f"{path}.{key}", out, rtol=rtol, atol=atol)


def logical_diff(
    a: Component,
    b: Component,
    *,
    rtol: float = 1e-6,
    atol: float = 1e-12,
) -> list[str]:
    """Return logical differences between two MF6 component trees.

    Ignores output directives and layout options that don't affect the meaning of
    stored values (classified by the logical spec), filenames, array control-record
    encodings, and string casing. Requires logical options, dimensions, arrays (within float
    tolerances), and list data to match.

    Parameters
    ----------
    a, b : Component
        Components (simulations, models, exchanges, or packages) to compare.
    rtol : float, optional
        Relative tolerance for floating-point comparisons.
    atol : float, optional
        Absolute tolerance for floating-point comparisons.

    Returns
    -------
    list[str]
        Human-readable descriptions of each logical difference; empty when equivalent.
    """
    diffs: list[str] = []
    _diff_components(a, b, a.dfn_name or type(a).__name__, diffs, rtol=rtol, atol=atol)
    return diffs
