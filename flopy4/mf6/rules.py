"""Check MODFLOW 6 rules that involve more than one component.

Each rule is one function. A rule takes the component it applies to (a
package, model, exchange, or solution), looks at the rest of the simulation
through the component's parents, and yields one message per violation. The
tables at the end of the module list the rules by the component type they
apply to.

MODFLOW 6 checks the same rules when it reads the input files. The checks
here report the problem earlier and name the Python objects involved.
Indices are 0-based in Python and are reported 1-based, as they appear in
MF6 input files.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal

import attrs
import numpy as np
from modflow_devtools.spec.logical import LogicalSpec, load_logical

from flopy4.mf6.component import Component
from flopy4.mf6.item import item_list_type
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.lazy_list import LazyTable
from flopy4.spec import reference_names

Rule = Callable[[Component], Iterator[str]]


@dataclass(frozen=True, slots=True)
class Violation:
    """A violated rule: the rule function's name, its severity, and a message."""

    rule: str
    severity: Literal["error", "warning"]
    message: str


# Advanced transport packages and the flow package type each one is paired with.
_APT_FLOW_TYPE = {
    "gwt-lkt": "gwf-lak",
    "gwt-sft": "gwf-sfr",
    "gwt-mwt": "gwf-maw",
    "gwt-uzt": "gwf-uzf",
    "gwe-lke": "gwf-lak",
    "gwe-sfe": "gwf-sfr",
    "gwe-mwe": "gwf-maw",
    "gwe-uze": "gwf-uzf",
}
_SSM = ("gwt-ssm", "gwe-ssm")
_FLOW_TRANSPORT_EXCHANGES = ("exg-gwfgwt", "exg-gwfgwe")
# Packages whose lists can refer to a cross-section in the model's CXS package.
_CXS_USERS = ("chf-cdb", "chf-dfw", "chf-zdg", "olf-dfw", "olf-zdg")
# Observation ID kinds, by the type of the ID column in a package's observation forms.
_OBS_KINDS = {
    "cellid": "cellid",
    "index": "integer",
    "integer": "integer",
    "double": "double",
    "string": "boundname",
}


# ---------------------------------------------------------------------------
# Names and lookups. MF6 names are case-insensitive.
# ---------------------------------------------------------------------------


@cache
def _logical() -> LogicalSpec:
    return load_logical()


def _name(component: Component) -> str:
    return str(component.name or type(component).__name__.lower())


def _same(a: Any, b: Any) -> bool:
    return str(a).lower() == str(b).lower()


def _find(components: Iterable[Component], name: Any) -> Component | None:
    return next((c for c in components if _same(_name(c), name)), None)


def _top(component: Component) -> Component:
    while component._parent is not None:
        component = component._parent
    return component


def _is_model(component: Component) -> bool:
    return component.dfn_name in _logical().simulation.models


def _is_exchange(component: Component) -> bool:
    return component.dfn_name.startswith("exg-")


def _models(component: Component) -> list[Component]:
    """Return the models of the component's simulation, or its standalone model."""
    top = _top(component)
    if top.dfn_name == "sim-nam":
        return list(getattr(top, "models", None) or ())
    return [top] if _is_model(top) else []


def _exchanges(component: Component) -> list[Component]:
    top = _top(component)
    if top.dfn_name == "sim-nam":
        return list(getattr(top, "exchanges", None) or ())
    return [top] if _is_exchange(top) else []


def _solutions(component: Component) -> list[Component]:
    top = _top(component)
    if top.dfn_name == "sim-nam":
        return list(getattr(top, "solutiongroup", None) or ())
    return [top] if top.dfn_name.startswith("sln-") else []


def _packages(owner: Component) -> list[Component]:
    """Return the packages of a model or exchange, leaving out its observations."""
    return [c for c in owner._children.values() if c.dfn_name != "utl-obs"]


def _package(component: Component, owner_name: Any, package_name: Any) -> Component | None:
    """Return a package by the name of its model or exchange and its own name."""
    owner = _find([*_models(component), *_exchanges(component)], owner_name)
    return None if owner is None else _find(_packages(owner), package_name)


def _owner_name(package: Component) -> str:
    return "" if package._parent is None else _name(package._parent)


def _exchange_models(exchange: Component) -> tuple[str, str]:
    """Return the names of the two models an exchange connects."""
    a = reference_names(getattr(exchange, "exgmnamea", None)) or ""
    b = reference_names(getattr(exchange, "exgmnameb", None)) or ""
    return str(a), str(b)


def _solution_models(solution: Component) -> list[str]:
    """Return the names of the models a solution solves."""
    if hasattr(solution, "_solved_models"):
        models = solution._solved_models()
    else:
        models = getattr(solution, "models", [])
    return [str(m) for m in (reference_names(models) or ()) if m]


def _flow_models(model: Component) -> list[str]:
    """Return the names of the flow models paired with a transport model by an exchange."""
    names: dict[str, str] = {}
    for exchange in _exchanges(model):
        flow, transport = _exchange_models(exchange)
        if exchange.dfn_name in _FLOW_TRANSPORT_EXCHANGES and _same(transport, _name(model)):
            names.setdefault(flow.lower(), flow)
    return list(names.values())


def _dis(model: Component) -> Component | None:
    """Return the model's discretization package, if it has one of an allowed type."""
    allowed = _logical().simulation.models[model.dfn_name].discretizations
    return next((c for c in model._children.values() if c.dfn_name in allowed), None)


# ---------------------------------------------------------------------------
# Lists, options and roles
# ---------------------------------------------------------------------------


def _groups(value: Any) -> Iterable[tuple[int | None, Any]]:
    """Return a list field's rows by stress period; a list outside a period has period None."""
    if isinstance(value, Mapping):
        return value.items()
    return [] if value is None else [(None, value)]


def _column(rows: Any, name: str) -> list[Any]:
    if isinstance(rows, ItemTable):
        return rows.values(name) if name in rows.columns else []
    return [getattr(r, name, None) for r in rows]


def _lists(component: Component, block: str | None = None) -> Iterator[tuple[int | None, Any]]:
    """Yield the rows of each list field of a component, optionally from one block only."""
    for f in attrs.fields(type(component)):  # type: ignore[arg-type]
        if item_list_type(f.type) is None:
            continue
        if block is None or f.metadata.get("block") == block:
            yield from _groups(getattr(component, f.name, None))


def _aux_names(package: Component) -> set[str]:
    aux = getattr(package, "auxiliary", None)
    return set() if aux is None else {str(a).lower() for a in np.atleast_1d(aux)}


def _boundnames(package: Component) -> set[str]:
    names: set[str] = set()
    for _, rows in _lists(package):
        if not isinstance(rows, LazyTable):
            names |= {str(b).lower() for b in _column(rows, "boundname") if b}
    return names


def _maxbound(package: Component) -> int | None:
    value = getattr(package, "maxbound", None)
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        return None
    return int(value)


def _role(package: Component, role: str) -> Any:
    """Return how a package implements a role in ``roles.toml``, or None if it does not.

    A role with a gate option, like the mover roles with ``MOVER``, is only
    implemented by a package that sets the option.
    """
    spec = _logical().roles.roles[role]
    impl = spec.implementations.get(package.dfn_name)
    if impl is None:
        return None
    gate = impl.when or spec.gate_option
    return impl if not gate or getattr(package, gate, False) else None


def _is_role_key(package: Component, impl: Any, index: int) -> bool:
    """Return whether a 0-based index names a feature of a package implementing a role.

    The role says where the package's features are: a key column of one of
    its lists (``packagedata.ifno``) or a count (``<=maxbound``).
    """
    if impl.bound is not None:
        dim = impl.bound.lstrip("<=")
        size = getattr(package, dim, None)
        if not isinstance(size, int):
            size = package.resolve_dims(dim).get(dim)
        if not isinstance(size, int):
            size = max((len(rows) for _, rows in _lists(package)), default=0)
        return 0 <= index < size
    if impl.path is not None:
        keys: set[int] = set()
        for path in [impl.path] if isinstance(impl.path, str) else impl.path:
            block, _, column = path.partition(".")
            for _, rows in _lists(package, block):
                keys |= {
                    int(v)
                    for v in _column(rows, column)
                    if v is not None and not isinstance(v, bool)
                }
        return index in keys
    return True


# ---------------------------------------------------------------------------
# Exchanges and solutions
# ---------------------------------------------------------------------------


def exchange_unknown_model(exchange: Component) -> Iterator[str]:
    """Require both models of an exchange to be models of the simulation."""
    for model in dict.fromkeys(_exchange_models(exchange)):
        if _find(_models(exchange), model) is None:
            yield f"Exchange {_name(exchange)} references unknown model {model}"


def exchange_model_type(exchange: Component) -> Iterator[str]:
    """Require the models of an exchange to have the types its name gives, in order.

    A GWF-GWT exchange connects a GWF model, named first, to a GWT model.
    """
    etype = exchange.dfn_name
    kinds = etype.removeprefix("exg-")
    expected = (f"{kinds[:3]}-nam", f"{kinds[3:]}-nam")
    if any(e not in _logical().simulation.models for e in expected):
        return
    for name, want in zip(_exchange_models(exchange), expected):
        model = _find(_models(exchange), name)
        if model is not None and model.dfn_name != want:
            yield (
                f"Exchange {_name(exchange)} ({etype}) expects model type {want}, "
                f"got {name} ({model.dfn_name})"
            )


def exchange_different_solutions(exchange: Component) -> Iterator[str]:
    """Require the models of a GWF-GWF, GWT-GWT or GWE-GWE exchange to share a solution."""
    if exchange.dfn_name not in ("exg-gwfgwf", "exg-gwtgwt", "exg-gwegwe"):
        return
    a, b = _exchange_models(exchange)
    solved = [{m.lower() for m in _solution_models(s)} for s in _solutions(exchange)]
    in_a = [s for s in solved if a.lower() in s]
    in_b = [s for s in solved if b.lower() in s]
    if in_a and in_b and not any(b.lower() in s for s in in_a):
        yield (
            f"Exchange {_name(exchange)}: coupled models {a} and {b} "
            "are not assigned to the same solution"
        )


def _grid_dims(model: Component | None) -> tuple[int, ...] | None:
    dis = None if model is None else _dis(model)
    if dis is None:
        return None
    names = ("nlay", "nrow", "ncol", "ncpl", "nodes")
    dims = dis.resolve_dims(*names)
    return tuple(int(dims.get(n, 0)) for n in names)


def flow_transport_grid_mismatch(exchange: Component) -> Iterator[str]:
    """Require the flow and transport models of a GWF-GWT or GWF-GWE exchange to share a grid."""
    if exchange.dfn_name not in _FLOW_TRANSPORT_EXCHANGES:
        return
    flow, transport = _exchange_models(exchange)
    dims = [_grid_dims(_find(_models(exchange), m)) for m in (flow, transport)]
    if None not in dims and dims[0] != dims[1]:
        yield (
            f"Exchange {_name(exchange)}: flow model {flow} and transport model {transport} "
            "have mismatched grid dimensions"
        )


def solution_unknown_model(solution: Component) -> Iterator[str]:
    """Require each model a solution lists to be a model of the simulation."""
    for model in _solution_models(solution):
        if _find(_models(solution), model) is None:
            yield f"Solution {_name(solution)} references unknown model {model}"


def solution_type_mismatch(solution: Component) -> Iterator[str]:
    """Require a solution to be of the type its models need.

    EMS solves particle tracking (PRT) models and IMS solves the others.
    """
    for name in _solution_models(solution):
        model = _find(_models(solution), name)
        if model is None:
            continue
        expected = _logical().simulation.models[model.dfn_name].solution
        if expected and solution.dfn_name != expected:
            yield (
                f"Model {name} ({model.dfn_name}) requires solution type {expected}, "
                f"but is assigned to {_name(solution)} ({solution.dfn_name})"
            )


# ---------------------------------------------------------------------------
# Models: required packages
# ---------------------------------------------------------------------------


def model_unassigned_solution(model: Component) -> Iterator[str]:
    """Require each model to be listed in a solution."""
    solved = [m for s in _solutions(model) for m in _solution_models(s)]
    if not any(_same(m, _name(model)) for m in solved):
        yield f"Model {_name(model)} is not assigned to any solution"


def model_missing_dis(model: Component) -> Iterator[str]:
    """Require each model to have a discretization package of a type its model type allows."""
    if _dis(model) is None:
        yield (
            f"Model {_name(model)} ({model.dfn_name}) is missing a required discretization package"
        )


def olf_missing_dfw(model: Component) -> Iterator[str]:
    """Require an OLF model to have a DFW package."""
    if model.dfn_name == "olf-nam" and not any(p.dfn_name == "olf-dfw" for p in _packages(model)):
        yield f"OLF model {_name(model)} requires a DFW package"


def _has_mover(component: Component, flow_model: str) -> bool:
    """Return whether a flow model has an MVR package, or a GWF-GWF exchange of the model does."""
    owners = [_find(_models(component), flow_model)]
    owners += [
        e
        for e in _exchanges(component)
        if e.dfn_name == "exg-gwfgwf" and any(_same(m, flow_model) for m in _exchange_models(e))
    ]
    return any(p.dfn_name == "gwf-mvr" for o in owners if o is not None for p in _packages(o))


def mvr_requires_mvt(model: Component) -> Iterator[str]:
    """Require a transport model to have MVT or MVE when its flow model uses MVR."""
    if any(p.dfn_name in ("gwt-mvt", "gwe-mve") for p in _packages(model)):
        return
    for flow in _flow_models(model):
        if _has_mover(model, flow):
            yield (
                f"Transport model {_name(model)} requires an MVT/MVE package "
                f"because flow model {flow} has MVR active"
            )


# ---------------------------------------------------------------------------
# HPC and cross-sections
# ---------------------------------------------------------------------------


def hpc_unknown_model(hpc: Component) -> Iterator[str]:
    """Require each model in the HPC PARTITIONS block to be a model of the simulation."""
    if hpc._parent is None:
        return
    for row in getattr(hpc, "partitions", None) or ():
        model = getattr(row, "mname", None)
        if model and _find(_models(hpc), model) is None:
            yield f"HPC partition in {_name(hpc)} references unknown model {model}"


def cxs_unknown_section(package: Component) -> Iterator[str]:
    """Require each ``idcxs`` in a package's lists to be a cross-section of the model's CXS."""
    model = package._parent
    cxs = None if model is None else getattr(model, "cxs", None)
    if cxs is None:
        return
    sections = {int(i) for i in _column(getattr(cxs, "packagedata", None) or (), "ifno")}
    for _, rows in _lists(package):
        for idcxs in _column(rows, "idcxs"):
            if idcxs is not None and int(idcxs) not in sections:
                yield (
                    f"Package {_name(package)} in model {_name(model)} "
                    f"references unknown cross-section idcxs={int(idcxs) + 1}"
                )


# ---------------------------------------------------------------------------
# Mover (MVR)
#
# A model's MVR moves water between packages of that model. An exchange's MVR
# moves water between packages of the exchange's two models, and names the
# model of each package. Providers and receivers are the packages listed for
# the mover roles in ``roles.toml``, with the MOVER option set.
# ---------------------------------------------------------------------------


def _mvr_models(mvr: Component) -> tuple[str, ...]:
    """Return the names of the models whose packages an MVR may move water between."""
    owner = mvr._parent
    return _exchange_models(owner) if _is_exchange(owner) else (_name(owner),)


def _mvr_packages(mvr: Component) -> Iterator[tuple[str, str]]:
    """Yield the model name and package name of each row of the MVR PACKAGES block."""
    if mvr._parent is None:
        return
    for row in getattr(mvr, "packages", None) or ():
        yield str(_owner_name(mvr) if row.mname is None else row.mname), str(row.pname)


def _mvr_moves(mvr: Component) -> Iterator[tuple[int, tuple[str, str, int], tuple[str, str, int]]]:
    """Yield each MVR PERIOD row as its 1-based period, provider and receiver.

    The provider and the receiver are each a model name, a package name and a
    0-based feature index.
    """
    if mvr._parent is None:
        return
    owner = _owner_name(mvr)
    for kper, rows in _groups(getattr(mvr, "stress_period_data", None)):
        for row in rows:
            provider = (str(row.mname1 or owner), str(row.pname1), int(row.id1))
            receiver = (str(row.mname2 or owner), str(row.pname2), int(row.id2))
            yield (kper or 0) + 1, provider, receiver


def _mvr_ends(mvr: Component, end: int) -> Iterator[tuple[int, str, str, int, Component]]:
    """Yield the providers (end 0) or receivers (end 1) of an MVR whose package exists."""
    for iper, *ends in _mvr_moves(mvr):
        model, pname, index = ends[end]
        package = _package(mvr, model, pname)
        if package is not None:
            yield iper, model, pname, index, package


def mvr_invalid_model(mvr: Component) -> Iterator[str]:
    """Require each model in the MVR PACKAGES block to be one the mover serves."""
    for model, _ in _mvr_packages(mvr):
        if not any(_same(model, m) for m in _mvr_models(mvr)):
            yield (
                f"MVR {_name(mvr)} (owner {_owner_name(mvr)}) references model {model} "
                "outside its binding scope"
            )


def mvr_unknown_package(mvr: Component) -> Iterator[str]:
    """Require each package in the MVR PACKAGES block to be a package of its model."""
    for model, pname in _mvr_packages(mvr):
        served = any(_same(model, m) for m in _mvr_models(mvr))
        if served and _package(mvr, model, pname) is None:
            yield (
                f"MVR {_name(mvr)} (owner {_owner_name(mvr)}) references unknown package "
                f"{pname} in model {model}"
            )


def mvr_not_mover(mvr: Component) -> Iterator[str]:
    """Require each package in the MVR PACKAGES block to set the MOVER option."""
    for model, pname in _mvr_packages(mvr):
        package = _package(mvr, model, pname)
        if package is None:
            continue
        if _role(package, "mover_provider") is None and _role(package, "mover_receiver") is None:
            yield (
                f"MVR {_name(mvr)} (owner {_owner_name(mvr)}) references package {pname} "
                f"in model {model} without MOVER enabled"
            )


def mvr_period_invalid_model(mvr: Component) -> Iterator[str]:
    """Require each model in an MVR PERIOD block to be one the mover serves."""
    for iper, *ends in _mvr_moves(mvr):
        for model, _, _ in ends:
            if not any(_same(model, m) for m in _mvr_models(mvr)):
                yield (
                    f"MVR {_name(mvr)} period {iper}: model {model} is outside "
                    f"binding scope of {_owner_name(mvr)}"
                )


def mvr_provider_not_role(mvr: Component) -> Iterator[str]:
    """Require each provider to be a package that can provide water, with MOVER set."""
    for iper, model, pname, _, package in _mvr_ends(mvr, 0):
        if _role(package, "mover_provider") is None:
            yield (
                f"MVR {_name(mvr)} period {iper}: provider {model}.{pname} "
                "does not play mover_provider role"
            )


def mvr_receiver_not_role(mvr: Component) -> Iterator[str]:
    """Require each receiver to be a package that can receive water, with MOVER set."""
    for iper, model, pname, _, package in _mvr_ends(mvr, 1):
        if _role(package, "mover_receiver") is None:
            yield (
                f"MVR {_name(mvr)} period {iper}: receiver {model}.{pname} "
                "does not play mover_receiver role"
            )


def mvr_bad_provider_id(mvr: Component) -> Iterator[str]:
    """Require ``id1`` to be a feature of the provider: a boundary, reach, well, outlet or cell."""
    for iper, model, pname, index, package in _mvr_ends(mvr, 0):
        role = _role(package, "mover_provider")
        if role is not None and not _is_role_key(package, role, index):
            yield (
                f"MVR {_name(mvr)} period {iper}: provider id {index + 1} "
                f"is not a valid mover_provider key of {model}.{pname}"
            )


def mvr_bad_receiver_id(mvr: Component) -> Iterator[str]:
    """Require ``id2`` to be a feature of the receiver: a reach, lake, well or cell."""
    for iper, model, pname, index, package in _mvr_ends(mvr, 1):
        role = _role(package, "mover_receiver")
        if role is not None and not _is_role_key(package, role, index):
            yield (
                f"MVR {_name(mvr)} period {iper}: receiver id {index + 1} "
                f"is not a valid mover_receiver key of {model}.{pname}"
            )


def mvr_self_move(mvr: Component) -> Iterator[str]:
    """Forbid moving water from a feature to itself."""
    for iper, provider, receiver in _mvr_moves(mvr):
        same_package = _same(provider[0], receiver[0]) and _same(provider[1], receiver[1])
        if same_package and provider[2] == receiver[2]:
            model, pname, index = provider
            yield (
                f"MVR {_name(mvr)} period {iper}: provider and receiver are the same "
                f"({model}.{pname} id {index + 1})"
            )


def mvr_unexpected_modelnames(mvr: Component) -> Iterator[str]:
    """Forbid the MODELNAMES option on a model's MVR.

    Only an exchange's MVR names models. FloPy writes MODELNAMES for an
    exchange's MVR itself.
    """
    owner = mvr._parent
    if owner is not None and _is_model(owner) and getattr(mvr, "modelnames", False):
        yield (
            f"Model-owned MVR {_name(mvr)} on {_name(owner)} cannot specify the MODELNAMES option"
        )


# ---------------------------------------------------------------------------
# Source and sink mixing (SSM), SPC and SPCA
#
# SSM belongs to a transport model and names packages of the paired flow
# model. A package in SOURCES takes concentrations or temperatures from an
# auxiliary variable; a package in FILEINPUT takes them from an SPC file
# (list-based) or an SPCA file (layer arrays).
# ---------------------------------------------------------------------------


def _ssm_names(ssm: Component, *blocks: str) -> Iterator[tuple[str, Any]]:
    """Yield the flow package name of each row of the SSM SOURCES and FILEINPUT blocks."""
    for block in blocks:
        for row in getattr(ssm, block, None) or ():
            yield str(row.pname), row


def ssm_unknown_flow_package(ssm: Component) -> Iterator[str]:
    """Require each package SSM names to be a package of the flow model."""
    model = ssm._parent
    if model is None:
        return
    for pname, _ in _ssm_names(ssm, "sources", "fileinput"):
        for flow in _flow_models(model):
            if _package(ssm, flow, pname) is None:
                yield (
                    f"SSM {_name(ssm)} in model {_name(model)} references unknown "
                    f"flow package {pname} in flow model {flow}"
                )


def ssm_unknown_aux(ssm: Component) -> Iterator[str]:
    """Require each auxiliary variable in SSM SOURCES to be one of the flow package."""
    model = ssm._parent
    if model is None:
        return
    for pname, row in _ssm_names(ssm, "sources"):
        for flow in _flow_models(model):
            package = _package(ssm, flow, pname)
            if package is not None and str(row.auxname).lower() not in _aux_names(package):
                yield (
                    f"SSM {_name(ssm)} in model {_name(model)} references unknown "
                    f"auxiliary {row.auxname} on {flow}.{pname}"
                )


def ssm_duplicate_source_fileinput(ssm: Component) -> Iterator[str]:
    """Forbid naming a flow package in both SOURCES and FILEINPUT."""
    model = ssm._parent
    if model is None:
        return
    in_files = {pname.lower() for pname, _ in _ssm_names(ssm, "fileinput")}
    for pname, _ in _ssm_names(ssm, "sources"):
        if pname.lower() in in_files:
            yield (
                f"SSM {_name(ssm)} in model {_name(model)} lists flow package {pname} "
                "in both SOURCES and FILEINPUT"
            )


def _apt_flow_package_name(package: Component) -> str:
    """Return the name of the flow package an advanced transport package is paired with."""
    return str(getattr(package, "flow_package_name", None) or _name(package))


def _spc_targets(spc: Component) -> Iterator[tuple[str, str, str, str, Component | None]]:
    """Yield what an SPC or SPCA file in SSM FILEINPUT supplies concentrations for.

    Each item is the file's label, the transport model name, a flow model
    name, the flow package name, and the flow package if the flow model has
    it. Yield nothing when an advanced transport package (LKT, SFT, MWT, UZT
    and the GWE equivalents) is paired with the flow package, because the
    advanced transport package then handles the flow package's transport.
    """
    ssm = spc._parent
    model = None if ssm is None else ssm._parent
    if model is None or ssm.dfn_name not in _SSM:
        return
    row = next((r for _, r in _ssm_names(ssm, "fileinput") if getattr(r, "spc", None) is spc), None)
    if row is None:
        return
    pname = str(getattr(spc, "flow_package", None) or row.pname)
    for package in _packages(model):
        if package.dfn_name in _APT_FLOW_TYPE and _same(_apt_flow_package_name(package), pname):
            return
    label = f"{_name(model)}.{_name(ssm)}.{_name(spc)}"
    for flow in _flow_models(model):
        yield label, _name(model), flow, pname, _package(spc, flow, pname)


def spc_on_layer_array(spc: Component) -> Iterator[str]:
    """Forbid a list-based SPC file for a layer-array package (RCHA, EVTA)."""
    if spc.dfn_name != "utl-spc":
        return
    for label, model, flow, pname, package in _spc_targets(spc):
        if package is not None and _role(package, "layer_array_bound") is not None:
            yield (
                f"List SPC {label} in model {model} cannot target layer-array package "
                f"{flow}.{pname}; use SPCA"
            )


def spca_not_layer_array(spca: Component) -> Iterator[str]:
    """Require an SPCA file to be for a layer-array package (RCHA, EVTA)."""
    if spca.dfn_name != "utl-spca":
        return
    for label, model, flow, pname, package in _spc_targets(spca):
        if package is not None and _role(package, "layer_array_bound") is None:
            yield (
                f"Array SPCA {label} in model {model} can only target layer-array packages "
                f"(RCHA/EVTA), not {flow}.{pname}"
            )


def spc_bad_bound(spc: Component) -> Iterator[str]:
    """Require each ``bndno`` in an SPC file to be a boundary of the flow package."""
    if spc.dfn_name != "utl-spc":
        return
    for label, _, flow, pname, package in _spc_targets(spc):
        if package is None:
            continue
        role = _role(package, "bound")
        if role is None:
            continue
        for kper, rows in _groups(getattr(spc, "stress_period_data", None)):
            for bndno in _column(rows, "bndno"):
                if bndno is not None and not _is_role_key(package, role, int(bndno)):
                    yield (
                        f"SPC {label} period {(kper or 0) + 1}: bndno {int(bndno) + 1} "
                        f"is not a valid bound key of {flow}.{pname}"
                    )


def spc_maxbound_too_small(spc: Component) -> Iterator[str]:
    """Require MAXBOUND of an SPC file to be at least MAXBOUND of the flow package."""
    if spc.dfn_name != "utl-spc":
        return
    for label, model, flow, pname, package in _spc_targets(spc):
        size = _maxbound(spc) or 0
        wanted = None if package is None else _maxbound(package)
        if wanted is not None and size < wanted:
            yield (
                f"SPC {label} in model {model} has maxbound {size} smaller than "
                f"flow package {flow}.{pname} maxbound {wanted}"
            )


def apt_missing_flow_pkg(package: Component) -> Iterator[str]:
    """Require an advanced transport package to have its flow package in the flow model.

    LKT and LKE need a LAK package, SFT and SFE an SFR, MWT and MWE a MAW,
    UZT and UZE a UZF. The flow package has the transport package's name
    unless FLOW_PACKAGE_NAME gives another.
    """
    model = package._parent
    if model is None:
        return
    flow_type = _APT_FLOW_TYPE[package.dfn_name]
    pname = _apt_flow_package_name(package)
    for flow in _flow_models(model):
        target = _package(package, flow, pname)
        if target is None or target.dfn_name != flow_type:
            yield (
                f"Advanced transport package {_name(package)} ({package.dfn_name}) in model "
                f"{_name(model)} requires {flow_type} package {pname} in flow model {flow}"
            )


# ---------------------------------------------------------------------------
# Observations (OBS)
#
# An OBS file belongs to a package, model or exchange: its target. The target
# defines the observation types it supports and, for each type, the forms
# ID and ID2 may take: a cellid, an integer, or a boundname.
# ---------------------------------------------------------------------------


def _obs_entries(obs: Component) -> Iterator[Any]:
    for block in getattr(obs, "continuous", None) or ():
        yield from getattr(block, "continuous", None) or ()


def _obs_target(obs: Component) -> str:
    """Return a label for the target of an OBS file: its owner, name and component type."""
    target = obs._parent
    parent = target._parent
    owner = _name(target) if parent is None or parent.dfn_name == "sim-nam" else _name(parent)
    return f"{owner}.{_name(target)} ({target.dfn_name})"


def _obs_forms(target: Component) -> dict[str, set[tuple[str, str]]]:
    """Return the ID forms a target accepts for each of its observation types."""
    forms: dict[str, set[tuple[str, str]]] = {}
    for obstype, ids in getattr(type(target), "observations", {}).items():
        forms[obstype.lower()] = {
            (
                _OBS_KINDS.get(form[0], "text"),
                _OBS_KINDS.get(form[1], "text") if len(form) > 1 else "none",
            )
            for form in ids
        }
    return forms


def _obs_kind(value: Any) -> str:
    """Return the form of an observation ID as given: a cellid, integer or boundname."""
    if value is None:
        return "none"
    if isinstance(value, tuple):
        return "cellid"
    if isinstance(value, bool):
        return "text"
    if isinstance(value, (int, np.integer)):
        return "integer"
    if isinstance(value, (float, np.floating)):
        return "double"
    return "boundname"


def _obs_with_boundnames(obs: Component) -> Iterator[Any]:
    """Yield the observations whose form is valid, on a target with boundnames, and uses one."""
    target = obs._parent
    if target is None or "boundnames" not in attrs.fields_dict(type(target)):
        return
    forms = _obs_forms(target)
    for entry in _obs_entries(obs):
        kinds = (_obs_kind(entry.id_), _obs_kind(entry.id2))
        if "boundname" in kinds and kinds in forms.get(str(entry.obstype).lower(), ()):
            yield entry


def obs_unobservable_target(obs: Component) -> Iterator[str]:
    """Require the target of an OBS file to support observations."""
    target = obs._parent
    if target is not None and not _obs_forms(target) and any(_obs_entries(obs)):
        yield f"OBS target {_obs_target(obs)} does not support observations"


def obs_unknown_type(obs: Component) -> Iterator[str]:
    """Require each observation type to be one the target supports."""
    forms = {} if obs._parent is None else _obs_forms(obs._parent)
    for entry in _obs_entries(obs):
        if forms and str(entry.obstype).lower() not in forms:
            yield f"OBS on {_obs_target(obs)}: unknown observation type {entry.obstype}"


def obs_invalid_form(obs: Component) -> Iterator[str]:
    """Require ID and ID2 to take a form the observation type accepts."""
    forms = {} if obs._parent is None else _obs_forms(obs._parent)
    for entry in _obs_entries(obs):
        kinds = (_obs_kind(entry.id_), _obs_kind(entry.id2))
        accepted = forms.get(str(entry.obstype).lower())
        if accepted is not None and kinds not in accepted:
            yield (
                f"OBS on {_obs_target(obs)} type {entry.obstype}: "
                f"invalid id form ({kinds[0]}, {kinds[1]})"
            )


def obs_boundname_without_option(obs: Component) -> Iterator[str]:
    """Require the target to set BOUNDNAMES when an observation ID is a boundname."""
    for entry in _obs_with_boundnames(obs):
        if not getattr(obs._parent, "boundnames", False):
            yield (
                f"OBS on {_obs_target(obs)} type {entry.obstype} "
                "uses a boundname without BOUNDNAMES enabled"
            )


def obs_unknown_boundname(obs: Component) -> Iterator[str]:
    """Require each boundname in an observation ID to be a boundname of the target."""
    target = obs._parent
    for entry in _obs_with_boundnames(obs):
        if not getattr(target, "boundnames", False):
            continue
        for value in (entry.id_, entry.id2):
            if _obs_kind(value) == "boundname" and str(value).lower() not in _boundnames(target):
                label = _obs_target(obs).rsplit(" (", 1)[0]
                yield f"OBS on {label} type {entry.obstype} references unknown boundname {value}"


# ---------------------------------------------------------------------------
# Options that cannot be combined, and packages that cannot
# ---------------------------------------------------------------------------


def npf_newton_perched(npf: Any) -> Iterator[str]:
    """Forbid PERCHED in NPF when the model sets NEWTON."""
    model = npf._parent
    if npf.perched and getattr(model, "newtonoptions", None) is not None:
        yield (
            f"NPF package {_name(npf)} in model {_owner_name(npf)}: "
            "PERCHED cannot be used with NEWTON"
        )


def npf_alt_avg_xt3d(npf: Any) -> Iterator[str]:
    """Forbid ALTERNATIVE_CELL_AVERAGING together with XT3D in NPF."""
    if npf.alternative_cell_averaging is not None and npf.xt3doptions is not None:
        yield (
            f"NPF package {_name(npf)} in model {_owner_name(npf)}: "
            "ALTERNATIVE_CELL_AVERAGING cannot be used with XT3D"
        )


def xt3d_with_gnc(npf: Any) -> Iterator[str]:
    """Forbid XT3D in NPF in a model with a GNC package."""
    model = npf._parent
    if model is None or npf.xt3doptions is None:
        return
    if any(p.dfn_name == "gwf-gnc" for p in _packages(model)):
        yield f"Model {_name(model)} cannot use XT3D in NPF together with a GNC package"


def sfr_ats_courant_no_storage(sfr: Any) -> Iterator[str]:
    """Require STORAGE in SFR when ATS_COURANT is given."""
    if sfr.ats_courant is not None and not sfr.storage:
        yield f"SFR package {_name(sfr)} in model {_owner_name(sfr)}: ATS_COURANT requires STORAGE"


def sfr_unit_and_length_time_conv(sfr: Any) -> Iterator[str]:
    """Forbid UNIT_CONVERSION together with LENGTH_CONVERSION or TIME_CONVERSION in SFR."""
    other = (sfr.length_conversion, sfr.time_conversion)
    if sfr.unit_conversion is not None and any(v is not None for v in other):
        yield (
            f"SFR package {_name(sfr)} in model {_owner_name(sfr)}: UNIT_CONVERSION "
            "cannot be combined with LENGTH_CONVERSION or TIME_CONVERSION"
        )


def lak_implicit_with_buy(lak: Component) -> Iterator[str]:
    """Forbid IMPLICIT in LAK in a model with a BUY package."""
    model = lak._parent
    if model is None or not getattr(lak, "implicit", False):
        return
    if any(p.dfn_name == "gwf-buy" for p in _packages(model)):
        yield f"LAK package {_name(lak)} in model {_name(model)}: IMPLICIT cannot be used with BUY"


def auxmultname_missing_aux(package: Component) -> Iterator[str]:
    """Require AUXMULTNAME to be one of the package's AUXILIARY variables."""
    name = getattr(package, "auxmultname", None)
    if name is not None and str(name).lower() not in _aux_names(package):
        yield (
            f"Package {_name(package)} in model {_owner_name(package)}: "
            f"AUXMULTNAME {name} is not declared in AUXILIARY"
        )


def array_input_disu(package: Component) -> Iterator[str]:
    """Forbid layer-array packages (RCHA, EVTA) in a model with a DISU grid."""
    model = package._parent
    dis = None if model is None or not _is_model(model) else _dis(model)
    if dis is not None and dis.dfn_name == "gwf-disu":
        yield (
            f"Layer-array package {_name(package)} ({package.dfn_name}) in model "
            f"{_name(model)} is not supported on DISU grids"
        )


# ---------------------------------------------------------------------------
# SFR reach connections
# ---------------------------------------------------------------------------


def _sfr_connections(sfr: Component) -> Iterator[tuple[int, int, bool]]:
    """Yield each connection in SFR CONNECTIONDATA as (reach, other reach, is downstream).

    MF6 writes a downstream reach as a negative number.
    """
    for row in getattr(sfr, "connectiondata", None) or ():
        for other, sign in getattr(row, "ic", None) or ():
            yield int(row.ifno), int(other), sign < 0


def sfr_conn_not_reciprocal(sfr: Component) -> Iterator[str]:
    """Require each SFR connection to be listed by both reaches, in opposite directions."""
    connections = set(_sfr_connections(sfr))
    for reach, other, downstream in connections:
        if (other, reach, not downstream) not in connections:
            yield (
                f"SFR package {_name(sfr)} in model {_owner_name(sfr)}: reach connection "
                f"{reach + 1} -> {other + 1} is not reciprocal"
            )


def sfr_cycle(sfr: Component) -> Iterator[str]:
    """Warn when following downstream connections from an SFR reach leads back to it."""
    downstream: dict[int, set[int]] = {}
    for reach, other, is_downstream in _sfr_connections(sfr):
        if is_downstream:
            downstream.setdefault(reach, set()).add(other)
    # Drop reaches that only lead out of the network; the rest lead to a cycle.
    upstream: dict[int, set[int]] = {}
    for reach, others in downstream.items():
        for other in others:
            upstream.setdefault(other, set()).add(reach)
    remaining = {reach: len(others) for reach, others in downstream.items()}
    ends = [r for r in upstream if r not in downstream]
    while ends:
        for reach in upstream.get(ends.pop(), ()):
            remaining[reach] -= 1
            if remaining[reach] == 0:
                del remaining[reach]
                ends.append(reach)
    for start in sorted(remaining):
        seen: set[int] = set()
        todo = list(downstream[start])
        while todo and start not in seen:
            reach = todo.pop()
            if reach not in seen and (reach in remaining or reach == start):
                seen.add(reach)
                todo += downstream.get(reach, ())
        if start in seen:
            yield (
                f"SFR package {_name(sfr)} in model {_owner_name(sfr)}: reach {start + 1} "
                "participates in a directed cycle"
            )


# ---------------------------------------------------------------------------
# The rules, by the component type they apply to
# ---------------------------------------------------------------------------

_MVR_KEY_RULES = (
    mvr_bad_provider_id,
    mvr_bad_receiver_id,
    mvr_invalid_model,
    mvr_not_mover,
    mvr_period_invalid_model,
    mvr_provider_not_role,
    mvr_receiver_not_role,
    mvr_unknown_package,
)
_SSM_KEY_RULES = (ssm_duplicate_source_fileinput, ssm_unknown_aux, ssm_unknown_flow_package)
_SPC_KEY_RULES = (spc_bad_bound, spc_on_layer_array, spca_not_layer_array)
_OBS_KEY_RULES = (
    obs_boundname_without_option,
    obs_invalid_form,
    obs_unknown_boundname,
    obs_unknown_type,
    obs_unobservable_target,
)

# Rules about names and indices that refer to another component. A package is
# checked against these before it is written.
KEY_RULES: dict[str, tuple[Rule, ...]] = {
    "gwf-mvr": _MVR_KEY_RULES,
    **dict.fromkeys(_SSM, _SSM_KEY_RULES),
    "utl-spc": _SPC_KEY_RULES,
    "utl-spca": _SPC_KEY_RULES,
    "utl-obs": _OBS_KEY_RULES,
    "utl-hpc": (hpc_unknown_model,),
    **dict.fromkeys(_CXS_USERS, (cxs_unknown_section,)),
}

# Other rules for a package of one type.
PACKAGE_RULES: dict[str, tuple[Rule, ...]] = {
    "gwf-mvr": (mvr_self_move, mvr_unexpected_modelnames),
    "utl-spc": (spc_maxbound_too_small,),
    "gwf-npf": (npf_alt_avg_xt3d, npf_newton_perched, xt3d_with_gnc),
    "gwf-sfr": (
        sfr_ats_courant_no_storage,
        sfr_conn_not_reciprocal,
        sfr_cycle,
        sfr_unit_and_length_time_conv,
    ),
    "gwf-lak": (lak_implicit_with_buy,),
    "gwf-rcha": (array_input_disu,),
    "gwf-evta": (array_input_disu,),
    **dict.fromkeys(_APT_FLOW_TYPE, (apt_missing_flow_pkg,)),
}

ANY_PACKAGE_RULES: tuple[Rule, ...] = (auxmultname_missing_aux,)
MODEL_RULES: tuple[Rule, ...] = (
    model_missing_dis,
    model_unassigned_solution,
    mvr_requires_mvt,
    olf_missing_dfw,
)
EXCHANGE_RULES: tuple[Rule, ...] = (
    exchange_different_solutions,
    exchange_model_type,
    exchange_unknown_model,
    flow_transport_grid_mismatch,
)
SOLUTION_RULES: tuple[Rule, ...] = (solution_type_mismatch, solution_unknown_model)

_WARNINGS = frozenset({sfr_cycle})


def _check(component: Component, rules: Iterable[Rule]) -> list[Violation]:
    violations = []
    for rule in rules:
        severity: Literal["error", "warning"] = "warning" if rule in _WARNINGS else "error"
        for message in dict.fromkeys(rule(component)):
            violations.append(Violation(rule.__name__, severity, message))
    return violations


def _rules_for(component: Component) -> list[Rule]:
    dfn = component.dfn_name
    rules = [*KEY_RULES.get(dfn, ()), *PACKAGE_RULES.get(dfn, ())]
    if _is_model(component):
        rules += MODEL_RULES
    elif _is_exchange(component):
        rules += EXCHANGE_RULES
    elif dfn.startswith("sln-"):
        rules += SOLUTION_RULES
    elif dfn != "sim-nam":
        rules += ANY_PACKAGE_RULES
    return rules


def evaluate_rules(component: Component) -> list[Violation]:
    """Check every rule on the simulation, or the standalone model, that holds a component.

    Parameters
    ----------
    component : Component
        Simulation, model, exchange, solution or package. Its top-level
        parent and everything below that parent are checked.

    Returns
    -------
    list[Violation]
        Errors and warnings, in the order the components are visited.
    """
    violations: list[Violation] = []
    seen: set[int] = set()
    todo = [_top(component), component]
    while todo:
        current = todo.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        violations += _check(current, _rules_for(current))
        todo += current._children.values()
    return violations


def package_rule_violations(pkg: Component) -> list[Violation]:
    """Check the rules about a package's references to other components.

    Parameters
    ----------
    pkg : Component
        Package to check, attached to its model, exchange or simulation.

    Returns
    -------
    list[Violation]
        Violations of the rules in ``KEY_RULES`` for the package's type.
    """
    return _check(pkg, KEY_RULES.get(pkg.dfn_name, ()))
