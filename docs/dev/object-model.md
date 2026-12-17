# Object model

This page covers how components are built, connected and sized. Terms
follow MODFLOW 6, and flopy4's own are in the [glossary](glossary.md).

## Components

A simulation is a tree of components. The simulation is the root, its
children are models and its own packages (TDIS, solutions, exchanges),
and packages are leaves, except that a package can have subpackages (a
WEL's OBS, an NPF's TVK).

```text
Component
 |-- WorkspaceComponent
 |    |-- Simulation    children: Tdis, models, solutions, exchanges, utilities
 |    `-- Model         children: packages
 `-- Package            children: subpackages (OBS, TS, TVK, ...)
      |-- Solution
      `-- Exchange
```

| class | module | adds |
|---|---|---|
| `Component` | `component.py` | name, parent, filename, child access, `load`, `write`, `to_xarray` |
| `WorkspaceComponent` | `component.py` | a `workspace` directory; base of the simulation and models |
| `Model` | `model.py` | the simulation's workspace, its solution and exchanges |
| `Package` | `package.py` | griddata, list and period data handling |
| `Solution`, `Exchange` | `solution.py`, `exchange.py` | the models they solve or connect |

Each concrete class is generated (see [code generation](codegen.md)), and
registered by DFN name in `FNAMES` and by file type in `FTYPES`. The
loader finds the class for a name file row there.

## Fields

Components are `attrs` classes, and their fields' metadata is their
schema: a field's block, its shape in DFN dimensions, whether it's
optional, layered, a time series. The helpers in `flopy4/mf6/spec.py` set
it, and `spec.fields(cls)`, `spec.blocks_dict(cls)` and
`spec.block_keys(cls, block)` read it.

Values are plain Python and numpy: scalars, paths, arrays (numpy, xarray
or dask), lists of typed rows, and dicts by stress period. xarray datasets
are views (see [xarray](xarray.md)).

| DFN kind | value |
|---|---|
| keyword, string, integer, double | `bool`, `str`, `int`, `float` |
| griddata array | an array, or a scalar for `CONSTANT` |
| period array (RCHA, WELG) | `{kper: array}` |
| list block | `list[Item]` (see [list fields](list-fields.md)) |
| period list block | `{kper: list[Item]}` |
| file | `Path` |
| child | a component, or a list of them |

Stress periods are keyed from 0 (`kper`), and a period not given carries
on from the last one given.

## The tree

A component knows its parent (`parent`), and finds its children in its
child fields. A tree can be built either way:

```python
gwf = Gwf(dis=Dis(...), npf=Npf(...))   # top-down
Ic(parent=gwf, strt=1.0)                # bottom-up
gwf["ic"] = Ic(strt=1.0)                # by key
ic.parent = other_gwf                   # move
```

- A component is a `MutableMapping` of its children, by name. It finds
  them again on each access, so there's no cache to go stale.
- Attaching an unnamed component names it. A name a sibling already has
  raises.
- Solutions and exchanges refer to models, by name or by object, and are
  resolved against the simulation's models. A copy attached to another
  simulation refers to that simulation's models of the same names.
- Writing makes name file rows from the tree, and loading makes the tree
  from them (`converter/binding.py`).

## Construction

After `attrs` sets the fields, `Package.__attrs_post_init__`:

1. converts list input (Items, tuples, dicts) to typed rows, and sets each
   list's row-count dimension;
2. converts period array input;
3. normalizes griddata, and broadcasts scalars to their full shape if it
   knows the package's dimensions yet, from `dims` or, for a grid package,
   its own fields;
4. calls `Component.__attrs_post_init__`, which sets its children's
   parents and names.

A package attached to a model later keeps its values as given, so a
scalar stays a scalar and is written as `CONSTANT`.

The `LegacyKwargs` metaclass (`legacy.py`) translates the flopy3 keywords
a class still takes, with a deprecation warning.

## Dimensions

Components provide dimensions to other components in the tree, or look
them up there. Two protocols in `flopy4/dimensions.py`, which knows
nothing about MF6, say how:

- a `DimensionProvider` publishes sizes (`get_dims()`);
- a `DimensionResolver` looks them up (`resolve_dims(*names)`).

Every component is a resolver. Grid packages (DIS, DISV, DISU) and TDIS
are providers too, through `DimsProviderMethods`. A provider publishes
only the dimensions its DFN scopes beyond its own file, listed in its
class's `shared_dims`. A dimension may be a field (`nlay`), or derived
from fields by a `DerivedDim` (`nodes = nlay * nrow * ncol`), which is
read-only and `None` until everything it depends on is set.

A component looks for a dimension:

1. in its children, for a provider;
2. in its parent, recursively;
3. in its own `dims`, given at construction (`Npf(dims={"nodes": 100})`)
   or when loading a lone package.

Sources that disagree raise. Nothing is cached, since a provider's
dimensions can change. So a component can be built in any order, and sees
its dimensions as soon as a provider is reachable.

A package's own dimensions (its `DIMENSIONS` block, like `maxbound`) are
ordinary fields, each counting the rows of a list in the same package.
The package sets them from the rows at construction and before writing,
and assigning a count that disagrees with the rows raises. A bounded
count (`<=maxbound`) is the user's, so it's checked but never
overwritten.

Checks are eager where data enters (row counts, conflicting providers).
Otherwise an array's full shape is resolved when something needs it,
like writing or `to_xarray()`. Before writing anything,
`Simulation.write()` checks that every array can resolve its shape
(`validate_dimension_resolution()`).

## Period data

Period data is held as given, by period, and fills forward as in MF6.
What a new period block does to the last one depends on the package:

- in a list package (CHD, WEL, ...), it replaces all entries;
- in a layer array package (RCHA, EVTA), each array it gives replaces the
  last, and the others carry on;
- in a grid array package (CHDG, WELG), likewise, and `None` in a period
  clears every boundary;
- in an advanced package (SFR, LAK, MAW, UZF), it changes only the
  settings it names.

The module docstrings of `period_arrays.py` and `period_lists.py` have the
details. `Package.period_states()` gives the values each period holds, as
MF6 would see them (`period_state.py`).
