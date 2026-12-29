"""Convert between MF6 stress package layout variants using Layer 1 concept lenses.

Supports bidirectional conversions for layer-array recharge (``Rch`` <->
``Rcha``) and grid-array stresses (``Chd``/``Wel``/``Drn``/``Ghb``/``Riv`` <->
``Chdg``/``Welg``/``Drng``/``Ghbg``/``Rivg``), checking and reporting partiality
conditions declared in ``modflow_devtools.spec.logical`` concept files.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

import attrs
import numpy as np
from modflow_devtools.spec import load_logical

from flopy4.mf6._types import TimeArraySeriesRef, TimeSeriesRef
from flopy4.mf6.component import Component
from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.grid_lists import grid_to_list, list_class
from flopy4.mf6.gwf.rch import Rch
from flopy4.mf6.gwf.rcha import Rcha
from flopy4.mf6.gwf.wel import Wel
from flopy4.mf6.gwf.welg import Welg
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.package import Package
from flopy4.mf6.period_state import period_states

__all__ = [
    "ConversionReport",
    "LensConditionError",
    "concept_conditions",
    "grid_class",
    "grid_to_list",
    "list_class",
    "list_to_grid",
    "rch_to_rcha",
    "rcha_to_rch",
    "rcha_to_rch_report",
    "wel_to_welg",
    "welg_to_wel",
]

_GRID_CONCEPTS: dict[str, str] = {
    "gwf-chd": "chd",
    "gwf-chdg": "chd",
    "gwf-wel": "wel",
    "gwf-welg": "wel",
    "gwf-drn": "drn",
    "gwf-drng": "drn",
    "gwf-ghb": "ghb",
    "gwf-ghbg": "ghb",
    "gwf-riv": "riv",
    "gwf-rivg": "riv",
}


class LensConditionError(ValueError):
    """Raised when a package violates partiality conditions of a Layer 1 concept lens.

    Parameters
    ----------
    concept : str
        Logical concept name (for example, ``"recharge"`` or ``"wel"``).
    source : str
        Source component DFN name (for example, ``"gwf-rch"``).
    target : str
        Target component DFN name (for example, ``"gwf-rcha"``).
    reasons : tuple[str, ...]
        Specific condition violations preventing lossless conversion.
    """

    def __init__(
        self,
        concept: str,
        source: str,
        target: str,
        reasons: tuple[str, ...],
    ) -> None:
        self.concept = concept
        self.source = source
        self.target = target
        self.reasons = reasons
        detail = "; ".join(reasons)
        super().__init__(f"Cannot convert {source} to {target} (concept {concept!r}): {detail}")


T = TypeVar("T", bound=Package)


@dataclass(frozen=True, slots=True)
class ConversionReport(Generic[T]):
    """Result of a concept-lens package conversion with advisory notes.

    Attributes
    ----------
    package : T
        The converted target package instance.
    notes : tuple[str, ...]
        Advisory notes about lens partiality or runtime semantics (for example,
        when ``FIXED_CELL`` is off and top-layer cells are inactive).
    """

    package: T
    notes: tuple[str, ...] = ()


def concept_conditions(concept_name: str, variant_component: str) -> tuple[str, ...]:
    """Return partiality conditions declared in Layer 1 for ``variant_component``.

    Parameters
    ----------
    concept_name : str
        Concept name in ``logical/concepts/`` (for example, ``"recharge"`` or ``"wel"``).
    variant_component : str
        Component DFN name of the variant (for example, ``"gwf-rcha"`` or ``"gwf-welg"``).

    Returns
    -------
    tuple[str, ...]
        Partiality condition descriptions declared on that variant lens.
    """
    logical = load_logical()
    concept = logical.concepts.get(concept_name)
    if concept is None:
        return ()
    for variant in concept.variants:
        if variant.component == variant_component:
            return tuple(variant.partial_conditions)
    return ()


def grid_class(cls: type[Package]) -> type[Package]:
    """Return the grid-array stress package class corresponding to a list-based class.

    For example, ``Wel`` maps to ``Welg`` and ``Riv`` maps to ``Rivg``.

    Parameters
    ----------
    cls : type[Package]
        List-based stress package class (``Chd``, ``Wel``, ``Drn``, ``Ghb``, or ``Riv``).

    Returns
    -------
    type[Package]
        Matching grid-array stress package class.

    Raises
    ------
    TypeError
        If ``cls`` has no grid-array variant class.
    """
    if cls.dfn_name not in _GRID_CONCEPTS or cls.dfn_name.endswith("g"):
        raise TypeError(f"{cls.__name__} has no grid-array stress package variant")
    module = importlib.import_module(cls.__module__.rsplit(".", 1)[0])
    out = getattr(module, f"{cls.__name__}g", None)
    if out is None:
        raise TypeError(f"No grid-array package class found for {cls.__name__}")
    return out


def _shared_options(pkg: Package, target_cls: type[Package]) -> dict[str, Any]:
    target_fields = attrs.fields_dict(target_cls)  # type: ignore[arg-type]
    source_fields = attrs.fields_dict(type(pkg))  # type: ignore[arg-type]
    return {
        f.name: getattr(pkg, f.name)
        for f in target_fields.values()
        if f.metadata.get("block") == "options"
        and f.name in source_fields
        and not isinstance(getattr(pkg, f.name), Component)
    }


def _grid_shape_info(pkg: Package) -> tuple[str, tuple[int, ...]]:
    """Return ``(grid_kind, cell_shape)`` for DIS, DISV, or DISU grids."""
    dims = pkg.resolve_dims("nlay", "nrow", "ncol", "ncpl", "nodes")
    if all(k in dims for k in ("nlay", "nrow", "ncol")):
        return "dis", (int(dims["nlay"]), int(dims["nrow"]), int(dims["ncol"]))
    if all(k in dims for k in ("nlay", "ncpl")):
        return "disv", (int(dims["nlay"]), int(dims["ncpl"]))
    if "nodes" in dims:
        return "disu", (int(dims["nodes"]),)
    raise ValueError(
        f"{type(pkg).__name__} requires grid dimensions (attach to a model with a discretization "
        "package or set dims)"
    )


def _iter_rows(rows: Any) -> list[Any]:
    if isinstance(rows, ItemTable):
        return list(rows)
    return list(rows or ())


def _row_has_ts(row: Any) -> bool:
    for f in attrs.fields(type(row)):
        val = getattr(row, f.name, None)
        if isinstance(val, TimeSeriesRef):
            return True
        if isinstance(val, tuple) and any(isinstance(v, TimeSeriesRef) for v in val):
            return True
    return False


def rcha_to_rch_report(pkg: Rcha, **kwargs: Any) -> ConversionReport[Rch]:
    """Convert a layer-array recharge package (``Rcha``) to list-based ``Rch`` with notes.

    Computes the effective per-column ``(recharge, irch, aux)`` state at each
    defined stress period, checks ``logical/concepts/recharge.toml`` partiality
    conditions, and returns a :class:`ConversionReport`.

    Parameters
    ----------
    pkg : Rcha
        Layer-array recharge package instance.
    **kwargs : Any
        Additional keyword arguments forwarded to ``Rch(...)`` (for example,
        ``parent`` or ``filename``).

    Returns
    -------
    ConversionReport
        Converted ``Rch`` package and any advisory notes.

    Raises
    ------
    LensConditionError
        If ``pkg`` uses time-array series references or lacks a layered grid.
    """
    reasons: list[str] = []
    notes: list[str] = []

    grid_kind, shape = _grid_shape_info(pkg)
    if grid_kind == "disu":
        reasons.append("grid must be layered (DIS or DISV, not DISU)")

    blocks, shapes, index = pkg.period_blocks()
    for kper, blk in blocks.items():
        for tag, val in blk.items():
            if isinstance(val, TimeArraySeriesRef):
                reasons.append(
                    f"period {kper} field {tag!r} uses time-array series {val.name!r} "
                    "(no list time-series names (uses TAS instead of TS))"
                )

    if reasons:
        raise LensConditionError("recharge", "gwf-rcha", "gwf-rch", tuple(reasons))

    # Advisory note when FIXED_CELL is off and top layer contains inactive cells
    active = pkg._active_cells()
    if active is not None and not pkg.fixed_cell:
        ncpl = int(np.prod(shape[1:]))
        if not bool(active[:ncpl].all()):
            notes.append(
                "FIXED_CELL is off and top-layer cells are inactive; MF6 routes recharge "
                "downward to the highest active cell at runtime"
            )

    kpers = sorted(blocks)
    if not kpers:
        options = _shared_options(pkg, Rch)
        return ConversionReport(Rch(**options, **kwargs), notes=tuple(notes))

    states = period_states(
        {i: blocks[k] for i, k in enumerate(kpers)},
        "layer",
        len(kpers),
        shapes,
        index=index,
    )
    names = getattr(pkg, "auxiliary", None)
    aux_names = [] if names is None else [str(n).lower() for n in np.atleast_1d(names)]
    ncpl = int(np.prod(shape[1:]))
    nlay = shape[0]

    spd: dict[int, list[Any]] = {}
    for i, kper in enumerate(kpers):
        rch_arr = np.asarray(states["recharge"][i], dtype=float).ravel()
        irch_arr = (
            np.asarray(states["irch"][i], dtype=np.int64).ravel()
            if "irch" in states
            else np.zeros(ncpl, dtype=np.int64)
        )
        aux_arrs = [np.asarray(states[f"aux:{name}"][i], dtype=float).ravel() for name in aux_names]
        rows: list[Any] = []
        for j in range(ncpl):
            rate = float(rch_arr[j])
            if rate == FILL_DNODATA:
                continue
            lay = int(irch_arr[j])
            if lay < 0 or lay >= nlay:
                continue
            if grid_kind == "dis":
                row_idx, col_idx = divmod(j, shape[2])
                cellid: tuple[int, ...] = (lay, row_idx, col_idx)
            else:
                cellid = (lay, j)
            if aux_names:
                aux_vals = tuple(
                    0.0 if float(a[j]) == FILL_DNODATA else float(a[j]) for a in aux_arrs
                )
                rows.append(Rch.StressPeriodData(cellid=cellid, recharge=rate, aux=aux_vals))
            else:
                rows.append(Rch.StressPeriodData(cellid=cellid, recharge=rate))
        spd[kper] = rows

    options = _shared_options(pkg, Rch)
    return ConversionReport(Rch(**options, stress_period_data=spd, **kwargs), notes=tuple(notes))


def rcha_to_rch(pkg: Rcha, **kwargs: Any) -> Rch:
    """Convert a layer-array recharge package (``Rcha``) to list-based ``Rch``.

    Parameters
    ----------
    pkg : Rcha
        Layer-array recharge package instance.
    **kwargs : Any
        Additional keyword arguments forwarded to ``Rch(...)``.

    Returns
    -------
    Rch
        Equivalent list-based recharge package.
    """
    return rcha_to_rch_report(pkg, **kwargs).package


def rch_to_rcha(pkg: Rch, **kwargs: Any) -> Rcha:
    """Convert a list-based recharge package (``Rch``) to layer-array ``Rcha``.

    Enforces the partiality conditions declared in ``logical/concepts/recharge.toml``:
    layered grid (DIS or DISV), no ``boundnames``, no ``TimeSeriesRef`` values,
    no ``surf_rate_specified``, and at most one entry per horizontal cell column
    per stress period.

    Parameters
    ----------
    pkg : Rch
        List-based recharge package instance.
    **kwargs : Any
        Additional keyword arguments forwarded to ``Rcha(...)``.

    Returns
    -------
    Rcha
        Equivalent layer-array recharge package.

    Raises
    ------
    LensConditionError
        If any partiality condition of the ``gwf-rcha`` lens is violated.
    """
    reasons: list[str] = []
    grid_kind, shape = _grid_shape_info(pkg)
    if grid_kind == "disu":
        reasons.append("grid must be layered (DIS or DISV, not DISU)")
    if getattr(pkg, "boundnames", False):
        reasons.append("boundnames option is not active")
    if getattr(pkg, "surf_rate_specified", False):
        reasons.append("surf_rate_specified is not supported by gwf-rcha")

    ncpl = int(np.prod(shape[1:])) if grid_kind != "disu" else 0
    spd = pkg.stress_period_data or {}

    names = getattr(pkg, "auxiliary", None)
    aux_names = [] if names is None else [str(n) for n in np.atleast_1d(names)]

    recharge_out: dict[int, np.ndarray] = {}
    irch_out: dict[int, np.ndarray] = {}
    aux_out: dict[int, dict[str, np.ndarray]] = {}
    any_nonzero_layer = False

    for kper in sorted(spd):
        rows = _iter_rows(spd[kper])
        seen_cols: set[int] = set()
        rate_arr = np.zeros(ncpl, dtype=np.float64) if ncpl else np.zeros(0, dtype=np.float64)
        lay_arr = np.zeros(ncpl, dtype=np.int64) if ncpl else np.zeros(0, dtype=np.int64)
        period_aux = {n: np.zeros(ncpl, dtype=np.float64) for n in aux_names} if ncpl else {}

        for row in rows:
            if _row_has_ts(row):
                reasons.append(f"period {kper}: no list time-series names (uses TAS instead of TS)")
                break
            if getattr(row, "boundname", None):
                reasons.append(f"period {kper}: boundnames option is not active")
                break
            if grid_kind == "disu":
                continue
            cellid = row.cellid
            if grid_kind == "dis":
                lay, r, c = int(cellid[0]), int(cellid[1]), int(cellid[2])
                col_idx = r * shape[2] + c
            else:
                lay, col_idx = int(cellid[0]), int(cellid[1])
            if col_idx in seen_cols:
                reasons.append(
                    f"period {kper}: at most one recharge entry per (row, col) or cell2d "
                    "column per stress period"
                )
                break
            seen_cols.add(col_idx)
            rate_arr[col_idx] = float(row.recharge)
            lay_arr[col_idx] = lay
            if lay != 0:
                any_nonzero_layer = True
            if aux_names and row.aux:
                for n, v in zip(aux_names, row.aux):
                    period_aux[n][col_idx] = float(v)

        recharge_out[kper] = rate_arr
        irch_out[kper] = lay_arr
        if aux_names:
            aux_out[kper] = period_aux

    if reasons:
        raise LensConditionError("recharge", "gwf-rch", "gwf-rcha", tuple(dict.fromkeys(reasons)))

    options = _shared_options(pkg, Rcha)
    rcha_kwargs: dict[str, Any] = {**options, "recharge": recharge_out or None, **kwargs}
    if any_nonzero_layer and irch_out:
        rcha_kwargs["irch"] = irch_out
    if aux_names and aux_out:
        rcha_kwargs["aux"] = aux_out
    return Rcha(**rcha_kwargs)


def list_to_grid(pkg: Package, **kwargs: Any) -> Package:
    """Convert a list-based stress package to grid-array form.

    Enforces the partiality conditions declared in ``logical/concepts/*.toml``:
    at most one entry per grid cell per stress period, no ``boundnames``, and
    no list ``TimeSeriesRef`` values.

    Parameters
    ----------
    pkg : Package
        List-based stress package instance.
    **kwargs : Any
        Additional keyword arguments forwarded to the target grid-array package
        constructor.

    Returns
    -------
    Package
        Equivalent grid-array stress package (``Chdg``, ``Welg``, ``Drng``, ``Ghbg``, or ``Rivg``).

    Raises
    ------
    LensConditionError
        If any partiality condition of the target grid-array lens is violated.
    """
    target_cls = grid_class(type(pkg))
    concept = _GRID_CONCEPTS[pkg.dfn_name]
    reasons: list[str] = []

    if getattr(pkg, "boundnames", False):
        reasons.append("boundnames option is not active")

    grid_kind, shape = _grid_shape_info(pkg)
    nodes = int(np.prod(shape))
    spd = getattr(pkg, "stress_period_data", None) or {}

    target_fields = attrs.fields_dict(target_cls)  # type: ignore[arg-type]
    stress_names = [
        f.name
        for f in target_fields.values()
        if f.metadata.get("block") == "period"
        and f.metadata.get("fill_forward")
        and not f.metadata.get("fk")
    ]
    names = getattr(pkg, "auxiliary", None)
    aux_names = [] if names is None else [str(n) for n in np.atleast_1d(names)]

    stress_out: dict[str, dict[int, np.ndarray | None]] = {s: {} for s in stress_names}
    aux_out: dict[int, dict[str, np.ndarray]] = {}

    for kper in sorted(spd):
        rows = _iter_rows(spd[kper])
        if not rows:
            for s in stress_names:
                stress_out[s][kper] = None
            continue

        seen_nodes: set[int] = set()
        period_stress = {s: np.full(nodes, FILL_DNODATA, dtype=np.float64) for s in stress_names}
        period_aux = {n: np.full(nodes, FILL_DNODATA, dtype=np.float64) for n in aux_names}

        for row in rows:
            if _row_has_ts(row):
                reasons.append(f"period {kper}: no list time-series names")
                break
            if getattr(row, "boundname", None):
                reasons.append(f"period {kper}: boundnames option is not active")
                break
            cellid = tuple(int(c) for c in row.cellid)
            node = int(np.ravel_multi_index(cellid, shape)) if len(shape) > 1 else cellid[0]
            if node in seen_nodes:
                reasons.append(f"period {kper}: at most one entry per grid cell per stress period")
                break
            seen_nodes.add(node)
            for s in stress_names:
                period_stress[s][node] = float(getattr(row, s))
            if aux_names and row.aux:
                for n, v in zip(aux_names, row.aux):
                    period_aux[n][node] = float(v)

        for s in stress_names:
            stress_out[s][kper] = period_stress[s]
        if aux_names:
            aux_out[kper] = period_aux

    if reasons:
        raise LensConditionError(
            concept, pkg.dfn_name, target_cls.dfn_name, tuple(dict.fromkeys(reasons))
        )

    options = _shared_options(pkg, target_cls)
    grid_kwargs: dict[str, Any] = {**options, **kwargs}
    for s in stress_names:
        if stress_out[s]:
            grid_kwargs[s] = stress_out[s]
    if aux_names and aux_out:
        grid_kwargs["aux"] = aux_out
    return target_cls(**grid_kwargs)


def wel_to_welg(pkg: Wel, **kwargs: Any) -> Welg:
    """Convert a list-based ``Wel`` package to grid-array ``Welg``."""
    return list_to_grid(pkg, **kwargs)  # type: ignore[return-value]


def welg_to_wel(pkg: Welg, **kwargs: Any) -> Wel:
    """Convert a grid-array ``Welg`` package to list-based ``Wel``."""
    return grid_to_list(pkg, **kwargs)  # type: ignore[return-value]
