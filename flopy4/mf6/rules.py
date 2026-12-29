"""Evaluate Layer 2 relational rules (``constraints.dl``) over MF6 component trees.

Uses the cached in-memory SQLite engine compiled from
``modflow_devtools.spec.rules`` inside a ``SAVEPOINT``/``ROLLBACK`` pair so
cross-component validation takes well under a millisecond per call without
allocating gridded arrays unless explicitly requested.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any

import attrs
import numpy as np
from modflow_devtools.spec import (
    LogicalSpec,
    RuleAnalysis,
    RuleProgram,
    RuleViolation,
    build_rule_schema,
    check_rules_strict,
    compile_sqlite_ddl,
    evaluate_sqlite,
    load_logical,
    load_rules,
)

from flopy4.mf6.component import Component, get_fnames
from flopy4.mf6.item import item_list_type
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.lazy_list import LazyTable
from flopy4.spec import reference_names

_LOCK = threading.Lock()

_OBS_KIND_MAP: dict[str, str] = {
    "cellid": "cellid",
    "index": "integer",
    "integer": "integer",
    "double": "double",
    "string": "boundname",
}

# Cross-component key, role, and observation predicates checked per package by `key_errors`.
_MVR_KEY_PREDICATES = (
    "err_mvr_invalid_model",
    "err_mvr_unknown_package",
    "err_mvr_not_mover",
    "err_mvr_period_invalid_model",
    "err_mvr_provider_not_role",
    "err_mvr_receiver_not_role",
    "err_mvr_bad_provider_id",
    "err_mvr_bad_receiver_id",
)
_SSM_KEY_PREDICATES = (
    "err_ssm_unknown_flow_package",
    "err_ssm_unknown_aux",
    "err_ssm_duplicate_source_fileinput",
)
_SPC_KEY_PREDICATES = (
    "err_spc_on_layer_array",
    "err_spca_not_layer_array",
    "err_spc_bad_bound",
)
_OBS_KEY_PREDICATES = (
    "err_obs_unobservable_target",
    "err_obs_unknown_type",
    "err_obs_invalid_form",
    "err_obs_boundname_without_option",
    "err_obs_unknown_boundname",
)
_HPC_KEY_PREDICATES = ("err_hpc_unknown_model",)
_CXS_KEY_PREDICATES = ("err_cxs_unknown_section",)

_CXS_REF_COMPONENTS = frozenset({"chf-cdb", "chf-dfw", "chf-zdg", "olf-dfw", "olf-zdg"})


@cache
def _engine() -> tuple[sqlite3.Connection, RuleProgram, RuleAnalysis, LogicalSpec]:
    """Build and cache the compiled in-memory SQLite Layer 2 rule database."""
    logical = load_logical()
    program = load_rules()
    rule_schema = build_rule_schema(logical)
    analysis = check_rules_strict(program, rule_schema)
    ddl = compile_sqlite_ddl(rule_schema, program, analysis)

    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.executescript(ddl)

    # Seed obs_form from compiled flopy4 component classes (matches Layer 3a 1:1).
    obs_rows: list[tuple[str, str, str, str, int]] = []
    for cname, cls in get_fnames().items():
        has_bn = "boundnames" in attrs.fields_dict(cls)  # type: ignore[arg-type]
        for obstype, forms in getattr(cls, "observations", {}).items():
            for form in forms:
                k1 = _OBS_KIND_MAP.get(form[0], "text")
                k2 = _OBS_KIND_MAP.get(form[1], "text") if len(form) > 1 else "none"
                needs_bn = int(has_bn and (k1 == "boundname" or k2 == "boundname"))
                obs_rows.append((cname, obstype, k1, k2, needs_bn))
    if obs_rows:
        con.executemany(
            'INSERT INTO "obs_form" ("component", "obstype", "id_kind", "id2_kind", '
            '"needs_boundnames") VALUES (?, ?, ?, ?, ?)',
            obs_rows,
        )
    con.commit()
    return con, program, analysis, logical


def _comp_name(comp: Component) -> str:
    return str(comp.name or type(comp).__name__.lower())


def _groups(value: Any) -> Iterable[tuple[int | None, Any]]:
    if isinstance(value, Mapping):
        return value.items()
    return [] if value is None else [(None, value)]


def _col_values(rows: Any, name: str) -> list[Any]:
    if isinstance(rows, ItemTable):
        if name not in rows.columns:
            return []
        return rows.values(name)
    return [getattr(r, name, None) for r in rows]


def _longest_list(comp: Component) -> int:
    most = 0
    for f in attrs.fields(type(comp)):  # type: ignore[arg-type]
        if item_list_type(f.type) is not None:
            for _, rows in _groups(getattr(comp, f.name, None)):
                most = max(most, len(rows))
    return most


def _resolve_bound(comp: Component, dim_expr: str) -> int:
    dim = dim_expr.lstrip("<=")
    val = getattr(comp, dim, None)
    if not isinstance(val, int):
        val = comp.resolve_dims(dim).get(dim)
    if not isinstance(val, int):
        val = _longest_list(comp)
    return int(val)


def _extract_block_int_keys(comp: Component, block: str, column: str) -> set[int]:
    keys: set[int] = set()
    for f in attrs.fields(type(comp)):  # type: ignore[arg-type]
        if f.metadata.get("block") != block or item_list_type(f.type) is None:
            continue
        for _, rows in _groups(getattr(comp, f.name, None)):
            for v in _col_values(rows, column):
                if v is not None and not isinstance(v, bool):
                    keys.add(int(v) + 1)
    return keys


def _obs_slot(value: Any) -> tuple[str, str]:
    if value is None:
        return "none", ""
    if isinstance(value, tuple):
        return "cellid", " ".join(str(int(x) + 1) for x in value)
    if isinstance(value, bool):
        return "text", str(value)
    if isinstance(value, (int, np.integer)):
        return "integer", str(int(value) + 1)
    if isinstance(value, (float, np.floating)):
        return "double", str(float(value))
    return "boundname", str(value)


def _insert_options_and_dims(
    con: sqlite3.Connection, owner: str, name: str, comp: Component
) -> None:
    from flopy4.mf6.exchange import Exchange

    opt_rows: list[tuple[str, str, str, str]] = []
    dim_rows: list[tuple[str, str, str, int]] = []
    aux_rows: list[tuple[str, str, str]] = []
    bn_rows: set[tuple[str, str, str]] = set()

    for f in attrs.fields(type(comp)):  # type: ignore[arg-type]
        block = f.metadata.get("block")
        val = getattr(comp, f.name, None)
        if block == "options":
            if f.name == "auxiliary" and val is not None:
                for aux_name in np.atleast_1d(val):
                    aux_rows.append((owner, name, str(aux_name)))
            elif f.metadata.get("type") == "keyword":
                if bool(val):
                    opt_rows.append((owner, name, f.name, "true"))
            elif f.metadata.get("type") == "record" and val is not None:
                kw = getattr(type(val), "_keyword", "") or f.name
                opt_rows.append((owner, name, str(kw).lower(), "true"))
                if f.name != str(kw).lower():
                    opt_rows.append((owner, name, f.name, "true"))
            elif val is not None and not f.metadata.get("child"):
                opt_rows.append((owner, name, f.name, str(val)))
        elif block == "dimensions":
            if isinstance(val, (int, np.integer)) and not isinstance(val, bool):
                dim_rows.append((owner, name, f.name, int(val)))

        if item_list_type(f.type) is not None and val is not None:
            for _, rows in _groups(val):
                if isinstance(rows, LazyTable):
                    continue
                for b in _col_values(rows, "boundname"):
                    if b:
                        bn_rows.add((owner, name, str(b)))

    # Computed maxbound (property on list packages)
    if isinstance(getattr(type(comp), "maxbound", None), property):
        mb = getattr(comp, "maxbound", None)
        if isinstance(mb, int):
            dim_rows.append((owner, name, "maxbound", mb))

    # Derive MODELNAMES when MVR is owned by an Exchange
    if comp.dfn_name == "gwf-mvr" and isinstance(comp._parent, Exchange):
        if not any(r[2] == "modelnames" for r in opt_rows):
            opt_rows.append((owner, name, "modelnames", "true"))

    if opt_rows:
        con.executemany(
            'INSERT INTO "pkg_option" ("owner", "name", "option", "value") VALUES (?, ?, ?, ?)',
            opt_rows,
        )
    if dim_rows:
        con.executemany(
            'INSERT INTO "pkg_dim" ("owner", "name", "dim", "value") VALUES (?, ?, ?, ?)',
            dim_rows,
        )
    if aux_rows:
        con.executemany(
            'INSERT INTO "pkg_aux" ("owner", "name", "auxname") VALUES (?, ?, ?)',
            aux_rows,
        )
    if bn_rows:
        con.executemany(
            'INSERT INTO "pkg_boundname" ("owner", "name", "boundname") VALUES (?, ?, ?)',
            list(bn_rows),
        )


def _insert_role_keys(
    con: sqlite3.Connection, owner: str, name: str, comp: Component, logical: LogicalSpec
) -> None:
    dfn = comp.dfn_name
    rows: list[tuple[str, str, str, int]] = []
    for role_name, role_spec in logical.roles.roles.items():
        impl = role_spec.implementations.get(dfn)
        if impl is None:
            continue
        gate = impl.when or role_spec.gate_option
        if gate and not getattr(comp, gate, False):
            continue
        if impl.bound is not None:
            n = _resolve_bound(comp, impl.bound)
            for k in range(1, n + 1):
                rows.append((owner, name, role_name, k))
        elif impl.path is not None:
            paths = [impl.path] if isinstance(impl.path, str) else list(impl.path)
            keys: set[int] = set()
            for p in paths:
                if "." in p:
                    blk, col = p.split(".", 1)
                    keys |= _extract_block_int_keys(comp, blk, col)
            for k in sorted(keys):
                rows.append((owner, name, role_name, k))
    if rows:
        con.executemany(
            'INSERT INTO "role_key" ("owner", "package", "role", "key_id") VALUES (?, ?, ?, ?)',
            rows,
        )


def _insert_obs_entries(
    con: sqlite3.Connection,
    target_owner: str,
    target_name: str,
    target_type: str,
    obs: Component,
) -> None:
    rows: list[tuple[str, str, str, str, str, str, str, str]] = []
    for block in getattr(obs, "continuous", None) or ():
        for entry in getattr(block, "continuous", None) or ():
            k1, t1 = _obs_slot(getattr(entry, "id_", None))
            k2, t2 = _obs_slot(getattr(entry, "id2", None))
            rows.append(
                (
                    target_owner,
                    target_name,
                    target_type,
                    str(entry.obstype),
                    k1,
                    t1,
                    k2,
                    t2,
                )
            )
    if rows:
        con.executemany(
            'INSERT INTO "obs_entry" ("target_owner", "target", "target_type", "obstype", '
            '"id_kind", "id_text", "id2_kind", "id2_text") VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            rows,
        )


def _insert_package_data(
    con: sqlite3.Connection, owner: str, pkg: Component, logical: LogicalSpec
) -> None:
    name = _comp_name(pkg)
    dfn = pkg.dfn_name
    con.execute(
        'INSERT INTO "package" ("owner", "name", "package_type") VALUES (?, ?, ?)',
        (owner, name, dfn),
    )
    _insert_options_and_dims(con, owner, name, pkg)
    _insert_role_keys(con, owner, name, pkg, logical)

    # Observations owned by this package
    obs_child = getattr(pkg, "obs", None)
    if obs_child is not None:
        _insert_obs_entries(con, owner, name, dfn, obs_child)

    # Mover (gwf-mvr)
    if dfn == "gwf-mvr":
        pkg_rows = []
        for row in getattr(pkg, "packages", None) or ():
            mname = row.mname if row.mname is not None else owner
            pkg_rows.append((owner, name, str(mname), str(row.pname)))
        if pkg_rows:
            con.executemany(
                'INSERT INTO "mvr_pkg" ("mvr_owner", "mvr", "mname", "pname") VALUES (?, ?, ?, ?)',
                pkg_rows,
            )
        per_rows = []
        for kper, rows in _groups(getattr(pkg, "stress_period_data", None)):
            iper = (kper or 0) + 1
            for row in rows:
                m1 = row.mname1 if row.mname1 is not None else owner
                m2 = row.mname2 if row.mname2 is not None else owner
                per_rows.append(
                    (
                        owner,
                        name,
                        iper,
                        str(m1),
                        str(row.pname1),
                        int(row.id1) + 1,
                        str(m2),
                        str(row.pname2),
                        int(row.id2) + 1,
                    )
                )
        if per_rows:
            con.executemany(
                'INSERT INTO "mvr_period" ("mvr_owner", "mvr", "iper", "mname1", "pname1", '
                '"id1", "mname2", "pname2", "id2") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                per_rows,
            )

    # Source/Sink Mixing (gwt-ssm, gwe-ssm) + hosted Spc/Spca
    elif dfn in ("gwt-ssm", "gwe-ssm"):
        src_rows = [
            (owner, name, str(r.pname), str(r.srctype), str(r.auxname))
            for r in (getattr(pkg, "sources", None) or ())
        ]
        if src_rows:
            con.executemany(
                'INSERT INTO "ssm_source" ("model", "ssm", "pname", "srctype", "auxname") '
                "VALUES (?, ?, ?, ?, ?)",
                src_rows,
            )
        fi_rows = []
        spc_rows = []
        spc_entry_rows = []
        for r in getattr(pkg, "fileinput", None) or ():
            spc = getattr(r, "spc", None)
            spc_id = f"{owner}.{name}.{_comp_name(spc)}" if spc is not None else ""
            fi_rows.append((owner, name, str(r.pname), spc_id))
            if spc is not None:
                # Populate hosted attributes if not yet stamped
                flow_pkg = getattr(spc, "flow_package", None) or str(r.pname)
                mixed = int(bool(getattr(r, "mixed", False) or getattr(spc, "mixed", False)))
                mb = getattr(spc, "maxbound", None)
                spc_rows.append(
                    (
                        spc_id,
                        name,
                        owner,
                        spc.dfn_name,
                        str(flow_pkg),
                        mixed,
                        int(mb) if isinstance(mb, int) else 0,
                    )
                )
                for kper, rows in _groups(getattr(spc, "stress_period_data", None)):
                    iper = (kper or 0) + 1
                    for bndno in _col_values(rows, "bndno"):
                        if bndno is not None:
                            spc_entry_rows.append((spc_id, iper, int(bndno) + 1))
        if fi_rows:
            con.executemany(
                'INSERT INTO "ssm_fileinput" ("model", "ssm", "pname", "spc") VALUES (?, ?, ?, ?)',
                fi_rows,
            )
        if spc_rows:
            con.executemany(
                'INSERT INTO "spc" ("id", "ssm", "owner_model", "spc_type", "flow_package", '
                '"mixed", "maxbound") VALUES (?, ?, ?, ?, ?, ?, ?)',
                spc_rows,
            )
        if spc_entry_rows:
            con.executemany(
                'INSERT INTO "spc_entry" ("spc", "iper", "bndno") VALUES (?, ?, ?)',
                spc_entry_rows,
            )

    # Cross-sections (chf-cxs) and references (chf-*/olf-*)
    elif dfn == "chf-cxs":
        sec_rows = [
            (owner, int(ifno) + 1)
            for ifno in _col_values(getattr(pkg, "packagedata", None) or (), "ifno")
            if ifno is not None
        ]
        if sec_rows:
            con.executemany(
                'INSERT INTO "cxs_section" ("model", "ifno") VALUES (?, ?)',
                sec_rows,
            )
    elif dfn in _CXS_REF_COMPONENTS:
        ref_rows = []
        for f in attrs.fields(type(pkg)):  # type: ignore[arg-type]
            if item_list_type(f.type) is None:
                continue
            for _, rows in _groups(getattr(pkg, f.name, None)):
                for idcxs in _col_values(rows, "idcxs"):
                    if idcxs is not None:
                        ref_rows.append((owner, name, int(idcxs) + 1))
        if ref_rows:
            con.executemany(
                'INSERT INTO "cxs_ref" ("model", "pkg", "idcxs") VALUES (?, ?, ?)',
                ref_rows,
            )

    # SFR connections (for reciprocity and cycle rules)
    elif dfn == "gwf-sfr":
        conn_rows = []
        for row in getattr(pkg, "connectiondata", None) or ():
            ifno = int(row.ifno) + 1
            for target_idx, sign in getattr(row, "ic", None) or ():
                direction = "downstream" if sign < 0 else "upstream"
                conn_rows.append((owner, name, ifno, int(target_idx) + 1, direction))
        if conn_rows:
            con.executemany(
                'INSERT INTO "sfr_conn" ("model", "pkg", "ifno", "target", "direction") '
                "VALUES (?, ?, ?, ?, ?)",
                conn_rows,
            )


def _insert_model(
    con: sqlite3.Connection, model: Component, logical: LogicalSpec, *, include_cells: bool = False
) -> None:
    mname = _comp_name(model)
    mtype = model.dfn_name
    dis = None
    for child in model._children.values():
        if child.dfn_name.endswith(("-dis", "-disv", "-disu", "-dis2d", "-disv1d", "-disv2d")):
            dis = child
            break
    grid_type = dis.dfn_name.split("-", 1)[1] if dis is not None and "-" in dis.dfn_name else ""
    con.execute(
        'INSERT INTO "model" ("name", "model_type", "grid_type") VALUES (?, ?, ?)',
        (mname, mtype, grid_type),
    )
    _insert_options_and_dims(con, mname, mname, model)

    if dis is not None:
        dims = dis.resolve_dims("nlay", "nrow", "ncol", "ncpl", "nodes")
        con.execute(
            'INSERT INTO "model_grid_dim" ("model", "nlay", "nrow", "ncol", "ncpl", "nodes") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                mname,
                int(dims.get("nlay", 0)),
                int(dims.get("nrow", 0)),
                int(dims.get("ncol", 0)),
                int(dims.get("ncpl", 0)),
                int(dims.get("nodes", 0)),
            ),
        )
        if include_cells:
            _insert_grid_cells(con, mname, dis)

    for child in model._children.values():
        if child.dfn_name == "utl-obs":
            _insert_obs_entries(con, mname, mname, mtype, child)
        else:
            _insert_package_data(con, mname, child, logical)


def _insert_grid_cells(con: sqlite3.Connection, mname: str, dis: Component) -> None:
    top = getattr(dis, "top", None)
    botm = getattr(dis, "botm", None)
    if top is None or botm is None:
        return
    dims = dis.resolve_dims("nlay", "ncpl", "nodes")
    nlay = int(dims.get("nlay", 1))
    ncpl = int(dims.get("ncpl", 0))
    nodes = int(dims.get("nodes", nlay * ncpl))
    if not nodes or not ncpl:
        return
    top_arr = np.broadcast_to(np.asarray(top, dtype=float), (ncpl,)).ravel()
    bot_arr = np.broadcast_to(np.asarray(botm, dtype=float), (nodes,)).ravel()
    idomain = getattr(dis, "idomain", None)
    if idomain is not None:
        idom_arr = np.broadcast_to(np.asarray(idomain, dtype=int), (nodes,)).ravel()
    else:
        idom_arr = np.ones(nodes, dtype=int)
    cell_rows = []
    for lay in range(nlay):
        for j in range(ncpl):
            idx = lay * ncpl + j
            cell_top = float(top_arr[j]) if lay == 0 else float(bot_arr[(lay - 1) * ncpl + j])
            cell_rows.append((mname, idx + 1, cell_top, float(bot_arr[idx]), int(idom_arr[idx])))
    con.executemany(
        'INSERT INTO "grid_cell" ("model", "node", "top", "bot", "idomain") VALUES (?, ?, ?, ?, ?)',
        cell_rows,
    )


def _insert_exchange(con: sqlite3.Connection, exg: Component, logical: LogicalSpec) -> None:
    eid = _comp_name(exg)
    m1 = reference_names(getattr(exg, "exgmnamea", None)) or ""
    m2 = reference_names(getattr(exg, "exgmnameb", None)) or ""
    con.execute(
        'INSERT INTO "exchange" ("id", "exchange_type", "model1", "model2") VALUES (?, ?, ?, ?)',
        (eid, exg.dfn_name, str(m1), str(m2)),
    )
    _insert_options_and_dims(con, eid, eid, exg)
    for child in exg._children.values():
        if child.dfn_name == "utl-obs":
            _insert_obs_entries(con, eid, eid, exg.dfn_name, child)
        else:
            _insert_package_data(con, eid, child, logical)


def _insert_solution(con: sqlite3.Connection, sln: Component) -> None:
    sid = _comp_name(sln)
    con.execute(
        'INSERT INTO "solution" ("id", "solution_type", "mxiter") VALUES (?, ?, ?)',
        (sid, sln.dfn_name, 1),
    )
    models = sln._solved_models() if hasattr(sln, "_solved_models") else getattr(sln, "models", [])
    sm_rows = [(sid, str(m)) for m in (reference_names(models) or ()) if m]
    if sm_rows:
        con.executemany(
            'INSERT INTO "solution_model" ("solution", "model") VALUES (?, ?)',
            sm_rows,
        )


def _top_component(component: Component) -> Component:
    top = component
    while top._parent is not None:
        top = top._parent
    return top


def populate_sqlite(
    con: sqlite3.Connection,
    component: Component,
    logical: LogicalSpec,
    *,
    include_cells: bool = False,
) -> None:
    """Populate Layer 2 SQLite EDB tables from the simulation or subtree owning ``component``.

    Parameters
    ----------
    con : sqlite3.Connection
        Connection initialized with the compiled Layer 2 DDL.
    component : Component
        Any component in the simulation or standalone model/package subtree.
    logical : LogicalSpec
        Layer 1 logical specification (for role key extraction).
    include_cells : bool, optional
        If True, also populate per-cell ``grid_cell`` rows for structural geometry
        checks. Defaults to False so validation avoids materializing large arrays.
    """
    from flopy4.mf6.exchange import Exchange
    from flopy4.mf6.model import Model
    from flopy4.mf6.solution import Solution

    top = _top_component(component)
    if top.dfn_name == "sim-nam":
        tdis = getattr(top, "tdis", None)
        if tdis is not None:
            per_rows = [
                (i + 1, float(r.perlen), int(r.nstp))
                for i, r in enumerate(getattr(tdis, "perioddata", None) or ())
            ]
            if per_rows:
                con.executemany(
                    'INSERT INTO "tdis_period" ("iper", "perlen", "nstp") VALUES (?, ?, ?)',
                    per_rows,
                )
        for model in getattr(top, "models", None) or ():
            _insert_model(con, model, logical, include_cells=include_cells)
        for exg in getattr(top, "exchanges", None) or ():
            _insert_exchange(con, exg, logical)
        for sln in getattr(top, "solutiongroup", None) or ():
            _insert_solution(con, sln)
        hpc = getattr(top, "hpc", None)
        if hpc is not None:
            hpc_name = _comp_name(hpc)
            p_rows = [
                (hpc_name, str(r.mname))
                for r in (getattr(hpc, "partitions", None) or ())
                if getattr(r, "mname", None)
            ]
            if p_rows:
                con.executemany(
                    'INSERT INTO "hpc_partition" ("hpc", "mname") VALUES (?, ?)',
                    p_rows,
                )
    elif isinstance(top, Model):
        _insert_model(con, top, logical, include_cells=include_cells)
    elif isinstance(top, Exchange):
        _insert_exchange(con, top, logical)
    elif isinstance(top, Solution):
        _insert_solution(con, top)
    else:
        _insert_package_data(con, "", top, logical)

    # If the caller validated an Obs whose target lacks an `obs` field (unobservable target),
    # ensure its entries are still inserted so err_obs_unobservable_target fires.
    if component.dfn_name == "utl-obs" and component._parent is not None:
        target = component._parent
        if getattr(target, "obs", None) is not component:
            tname = _comp_name(target)
            parent = target._parent
            owner = (
                _comp_name(parent) if parent is not None and parent.dfn_name != "sim-nam" else tname
            )
            _insert_obs_entries(con, owner, tname, target.dfn_name, component)


def evaluate_rules(
    component: Component,
    *,
    predicates: Iterable[str] | None = None,
    include_cells: bool = False,
) -> list[RuleViolation]:
    """Evaluate Layer 2 Datalog rules against ``component``'s simulation tree.

    Parameters
    ----------
    component : Component
        Simulation, model, exchange, or package to validate.
    predicates : iterable of str, optional
        Specific violation predicate names to evaluate. When omitted, evaluates
        all error and warning views in ``constraints.dl``.
    include_cells : bool, optional
        If True, populate per-cell ``grid_cell`` tables for structural elevation checks.

    Returns
    -------
    list[RuleViolation]
        All matching violations reported by the Layer 2 rules.
    """
    con, program, analysis, logical = _engine()
    pred_set = frozenset(predicates) if predicates is not None else None
    with _LOCK:
        con.execute("SAVEPOINT flopy4_rules")
        try:
            populate_sqlite(con, component, logical, include_cells=include_cells)
            violations = evaluate_sqlite(con, program, analysis)
            if pred_set is not None:
                return [v for v in violations if v.predicate in pred_set]
            return violations
        finally:
            con.execute("ROLLBACK TO flopy4_rules")
            con.execute("RELEASE flopy4_rules")


def _predicates_for_package(pkg: Component) -> tuple[str, ...]:
    dfn = pkg.dfn_name
    if dfn == "gwf-mvr":
        return _MVR_KEY_PREDICATES
    if dfn in ("gwt-ssm", "gwe-ssm"):
        return _SSM_KEY_PREDICATES
    if dfn in ("utl-spc", "utl-spca"):
        return _SPC_KEY_PREDICATES
    if dfn == "utl-obs":
        return _OBS_KEY_PREDICATES
    if dfn == "utl-hpc":
        return _HPC_KEY_PREDICATES
    if dfn in _CXS_REF_COMPONENTS:
        return _CXS_KEY_PREDICATES
    return ()


def _belongs_to_package(violation: RuleViolation, pkg: Component) -> bool:
    """Return True if ``violation`` applies to ``pkg``."""
    dfn = pkg.dfn_name
    vals = violation.values
    if dfn == "gwf-mvr":
        owner = _comp_name(pkg._parent) if pkg._parent is not None else ""
        return (
            str(vals.get("mvr", "")).lower() == _comp_name(pkg).lower()
            and str(vals.get("mvr_owner", "")).lower() == owner.lower()
        )
    if dfn in ("gwt-ssm", "gwe-ssm"):
        owner = _comp_name(pkg._parent) if pkg._parent is not None else ""
        return (
            str(vals.get("ssm", "")).lower() == _comp_name(pkg).lower()
            and str(vals.get("tm", "")).lower() == owner.lower()
        )
    if dfn in ("utl-spc", "utl-spca"):
        ssm = pkg._parent
        model = ssm._parent if ssm is not None else None
        if ssm is None or model is None:
            return False
        spc_id = f"{_comp_name(model)}.{_comp_name(ssm)}.{_comp_name(pkg)}"
        return str(vals.get("spc_id", "")).lower() == spc_id.lower()
    if dfn == "utl-obs":
        target = pkg._parent
        if target is None:
            return False
        tname = _comp_name(target)
        parent = target._parent
        owner = _comp_name(parent) if parent is not None and parent.dfn_name != "sim-nam" else tname
        return (
            str(vals.get("target", "")).lower() == tname.lower()
            and str(vals.get("owner", "")).lower() == owner.lower()
        )
    if dfn == "utl-hpc":
        return str(vals.get("hpc", "")).lower() == _comp_name(pkg).lower()
    if dfn in _CXS_REF_COMPONENTS:
        owner = _comp_name(pkg._parent) if pkg._parent is not None else ""
        return (
            str(vals.get("pkg", "")).lower() == _comp_name(pkg).lower()
            and str(vals.get("m", "")).lower() == owner.lower()
        )
    return True


def package_rule_violations(pkg: Component) -> list[RuleViolation]:
    """Return Layer 2 cross-component key, role, and observation violations for ``pkg``.

    Returns immediately with an empty list for packages whose component type
    participates in no cross-component key/observation rules.
    """
    predicates = _predicates_for_package(pkg)
    if not predicates:
        return []
    if pkg.dfn_name == "utl-obs" and pkg._parent is None:
        return []
    if pkg.dfn_name == "gwf-mvr" and pkg._parent is None:
        return []
    if pkg.dfn_name in ("gwt-ssm", "gwe-ssm") and pkg._parent is None:
        return []
    if pkg.dfn_name in ("utl-spc", "utl-spca") and pkg._parent is None:
        return []
    if pkg.dfn_name == "utl-hpc" and pkg._parent is None:
        return []
    if pkg.dfn_name in _CXS_REF_COMPONENTS and (
        pkg._parent is None or getattr(pkg._parent, "cxs", None) is None
    ):
        return []
    violations = evaluate_rules(pkg, predicates=predicates)
    return [v for v in violations if _belongs_to_package(v, pkg)]
