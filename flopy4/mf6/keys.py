"""Validate local and cross-component keys on a package before writing.

Strictly local keys (``pk`` uniqueness within a local ``scope`` and local
``fk`` references to another list on the same component, such as LAK's
``outlets.lakein`` -> ``packagedata.ifno``, MVR's ``period.pname1`` ->
``packages.pname``, SFR's ``connectiondata.ic`` -> ``packagedata.ifno``, and
MAW's ``angledata.icon`` -> ``connectiondata.iconn``) are checked directly
against the package's own list fields.

All cross-component references, role keys (``mover_provider``,
``mover_receiver``, ``bound``, ``layer_array_bound``), SSM/SPC/SPCA bindings,
CXS/HPC lookups, and ``OBS`` target/type/form/boundname checks are evaluated
by the Layer 2 relational rule engine (``flopy4.mf6.rules``).
"""

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

import attrs

from flopy4.mf6.item import item_list_type
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.rules import package_rule_violations


def key_errors(pkg: Any) -> list[str]:
    """Return local and Layer 2 cross-component key validation errors for ``pkg``."""
    errors: list[str] = []
    for f in attrs.fields(type(pkg)):
        item = item_list_type(f.type)
        if item is None:
            continue
        arms = item if isinstance(item, tuple) else (item,)
        for kper, rows in _groups(getattr(pkg, f.name)):
            where = f"{type(pkg).__name__}.{f.name.lstrip('_')}"
            if kper is not None:
                where += f": period {kper}"
            for cls in arms:
                rows_ = [r for r in rows if isinstance(r, cls)] if len(arms) > 1 else rows
                errors += _row_errors(pkg, where, cls, rows_)
    errors += [v.message for v in package_rule_violations(pkg)]
    return errors


def _row_errors(pkg: Any, where: str, cls: type, rows: Any) -> list[str]:
    columns = {col.name: col for col in cls.fields()}  # type: ignore[attr-defined]
    errors = _column_errors(pkg, where, columns, rows)
    for col in columns.values():
        if col.metadata.get("type") == "union" and not col.metadata.get("union"):
            errors += _arm_errors(pkg, where, columns, rows, col.name)
    return errors


def _arm_errors(pkg: Any, where: str, columns: dict, rows: Any, name: str) -> list[str]:
    """Check local keys inside union-column arms, exposing enclosing row columns for scope."""
    by_arm: dict[Any, list] = {}
    for row, value in zip(_dicts(rows, columns), _values(rows, name)):
        if attrs.has(type(value)):
            arm_values = {f.name: getattr(value, f.name) for f in attrs.fields(type(value))}
            by_arm.setdefault(type(value), []).append(SimpleNamespace(**{**row, **arm_values}))
    errors: list[str] = []
    for arm, arm_rows in by_arm.items():
        arm_columns = {c.name: c for c in arm.fields()}
        visible = {**columns, **arm_columns}
        errors += _column_errors(pkg, where, visible, arm_rows, check=arm_columns)
    return errors


def _column_errors(
    pkg: Any, where: str, columns: dict, rows: Any, check: dict | None = None
) -> list[str]:
    errors: list[str] = []
    for col in (columns if check is None else check).values():
        meta = col.metadata
        if meta.get("type") not in ("string", "integer", "array"):
            continue
        if not (meta.get("pk") or meta.get("fk")):
            continue
        scope = meta.get("scope")
        values = _values(rows, col.name)
        if meta.get("type") == "array":
            values = [_element(v, meta) for row in values for v in row or ()]
            scopes: list[Any] = [None] * len(values)
        else:
            scopes = _values(rows, scope)
        keys = list(zip(scopes, values))
        if meta.get("pk"):
            errors += _duplicates(where, col.name, scope, keys)
        if fk := meta.get("fk"):
            parts = fk.split(".")
            if len(parts) == 2:
                errors += _local_dangling(pkg, where, col.name, scope, parts[0], parts[1], keys)
    return errors


def _duplicates(where: str, name: str, scope: str | None, keys: list[tuple]) -> list[str]:
    seen: set[tuple] = set()
    errors: list[str] = []
    for key in keys:
        if (k := _norm(key)) in seen:
            errors.append(f"{where}: {_describe(name, scope, key)} is listed more than once")
        seen.add(k)
    return errors


def _local_dangling(
    pkg: Any,
    where: str,
    name: str,
    scope: str | None,
    block: str,
    column: str,
    keys: list[tuple],
) -> list[str]:
    targets = _local_keys(pkg, block, column)
    errors: list[str] = []
    for key in keys:
        if key[1] is None:
            continue
        if _norm(key) not in targets:
            errors.append(f"{where}: {_describe(name, scope, key)} isn't in {block}")
    return errors


def _local_keys(owner: Any, block: str, column: str) -> set[tuple]:
    keys: set[tuple] = set()
    for f in attrs.fields(type(owner)):
        item = item_list_type(f.type)
        if f.metadata.get("block") != block or item is None or isinstance(item, tuple):
            continue
        pk = next(g for g in item.fields() if g.name == column)
        scope = pk.metadata.get("scope")
        for _, rows in _groups(getattr(owner, f.name)):
            keys |= {_norm(k) for k in zip(_values(rows, scope), _values(rows, column))}
    return keys


def _dicts(rows: Any, columns: dict) -> list[dict[str, Any]]:
    values = {name: _values(rows, name) for name in columns}
    return [{name: values[name][i] for name in columns} for i in range(len(rows))]


def _element(value: Any, meta: dict) -> Any:
    if meta.get("index") == "signed" and isinstance(value, tuple):
        return value[0]
    return value


def _groups(value: Any) -> Iterable[tuple[int | None, Any]]:
    if isinstance(value, dict):
        return value.items()
    return [] if value is None else [(None, value)]


def _values(rows: Any, name: str | None) -> list[Any]:
    if name is None:
        return [None] * len(rows)
    if isinstance(rows, ItemTable):
        return rows.values(name)
    return [getattr(r, name) for r in rows]


def _norm(key: tuple) -> tuple:
    return tuple(k.lower() if isinstance(k, str) else int(k) if _is_int(k) else k for k in key)


def _is_int(value: Any) -> bool:
    try:
        return int(value) == value and not isinstance(value, bool)
    except (TypeError, ValueError):
        return False


def _describe(name: str, scope: str | None, key: tuple) -> str:
    key = tuple(int(k) if _is_int(k) else k for k in key)
    if scope is None or key[0] is None:
        return f"{name} {key[1]!r}"
    return f"{name} {key[1]!r} ({scope} {key[0]!r})"
