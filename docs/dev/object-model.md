# Object model

How components are built, connected and sized. Terms follow MODFLOW 6,
with flopy4's in the [glossary](glossary.md).

## Components

A simulation is a tree of **components**. The simulation is the root,
models and the simulation's own packages (TDIS, solutions, exchanges) are
its children, and packages are leaves, except that a package can have
subpackages (a WEL's OBS, an NPF's TVK).

```text
Component
 |-- WorkspaceComponent
 |    |-- Simulation    children: Tdis, models, solutions, exchanges, utilities
 |    `-- Model         children: packages
 `-- Package            children: subpackages (OBS, TS, TVK, ...)
      |-- Solution
      `-- Exchange
```

| Class | Module | Adds |
|---|---|---|
| `Component` | `component.py` | name, parent, filename, child access, `load`, `write`, `to_xarray` |
| `WorkspaceComponent` | `component.py` | a `workspace` directory; base of the simulation and models |
| `Model` | `model.py` | the simulation's workspace, its solution and exchanges |
| `Package` | `package.py` | griddata, list and period data handling |
| `Solution`, `Exchange` | `solution.py`, `exchange.py` | the models they solve or connect |

Each concrete class is generated (see [code generation](codegen.md)) and
registered by DFN name in `FNAMES` and by file type in `FTYPES`, which the
loader uses to find the class for a name file row.

## Fields

Components are `attrs` classes. A field's metadata, set by the helpers in
`flopy4/mf6/spec.py`, is the component's schema: which block it belongs
to, its shape in DFN dimensions, whether it's optional, layered, a time
series. Introspect with `spec.fields(cls)`, `spec.blocks_dict(cls)` and
`spec.block_keys(cls, block)`.

Field values are plain Python and numpy: scalars, paths, numpy arrays
(or xarray or dask arrays), lists of typed rows, and dicts keyed by stress
period. xarray datasets are views (see [xarray](xarray.md)).

| DFN kind | Python value |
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

A component knows its parent (`_parent`, exposed as `parent`) and finds
its children from its child fields. Both directions work:

```python
gwf = Gwf(dis=Dis(...), npf=Npf(...))   # top-down
Ic(parent=gwf, strt=1.0)                # bottom-up
gwf["ic"] = Ic(strt=1.0)                # by key
ic.parent = other_gwf                   # move
```

- A component is also a `MutableMapping` of its children by name.
  `_children` is computed fresh on each access, so there's no cache to
  invalidate.
- Attaching an unnamed component gives it a name; a name clash with a
  sibling raises.
- Components that refer to models (solutions, exchanges) hold
  references that resolve against the simulation's models by name. A copy
  attached to another simulation is retargeted to that simulation's models.
- Name file rows ("bindings") are derived from the tree when writing, and
  build it when loading (`converter/binding.py`).

## Construction

`Package.__attrs_post_init__` runs, in order:

1. Coerce list input (Items, tuples, dicts) into typed rows,
   and set each list's row-count dimension.
2. Convert period array input.
3. Normalize griddata, and broadcast scalars to their full shape if the
   package's dimensions are known then: given as `dims`, or its own for a
   grid package.
4. `Component.__attrs_post_init__`: stamp parents and names on children.

A package attached to a model later keeps its values as given; a scalar
stays a scalar and is written as `CONSTANT`.

flopy3's constructor keywords that a class still accepts are translated
by the `LegacyKwargs` metaclass, with a deprecation warning
(`legacy.py`).

## Dimensions

Components provide dimensions to, or resolve them from, other components
in the tree. Two protocols in `flopy4/dimensions.py` define the contract,
independent of MF6:

- `DimensionProvider.get_dims()`: the sizes a component publishes.
- `DimensionResolver.resolve_dims(*names)`: look sizes up in the tree.

Every component is a resolver. Grid packages (DIS, DISV, DISU) and TDIS
are also providers, through `DimsProviderMethods`. A provider publishes
only the dimensions its DFN scopes beyond its own file, listed in the
class's `shared_dims`. They may be fields (`nlay`) or derived from fields
by a `DerivedDim` (`nodes = nlay * nrow * ncol`), which is read-only and
`None` until everything it depends on is set.

A component resolves a dimension by looking, in order:

1. in its children, for a provider;
2. in its parent, recursively;
3. in its own `dims`, given at construction (`Npf(dims={"nodes": 100})`)
   or when loading a lone package.

Disagreement between sources raises. Nothing is cached, since a provider's
dimensions can change. So a component can be built in any order and sees
its dimensions once a provider is reachable.

A package's own dimensions (its `DIMENSIONS` block, e.g. `maxbound`) are
local fields, each counting the rows of a list in the same package. The
package sets them from the rows at construction and before writing.
Assigning a count that disagrees with the rows raises. A bounded count
(`<=maxbound`) is the user's, so it's checked but never overwritten.

Checks are eager where data enters (row counts, conflicting providers),
lazy otherwise: an array's full shape is resolved when something needs it
(writing, `to_xarray()`). `Simulation.write()` first runs
`validate_dimension_resolution()`, which checks every array can resolve
its shape, and raises before writing anything if one can't.

## Period data

Period data is held as given, by period, and filled forward as MF6 does.
How a new period block affects the last depends on the package:

- **List packages** (CHD, WEL, ...): a block replaces all entries.
- **Layer array packages** (RCHA, EVTA): each array carries on until
  given again.
- **Grid array packages** (CHDG, WELG): arrays carry on, and `None` in a
  period clears every boundary.
- **Advanced packages** (SFR, LAK, MAW, UZF): a block changes only the
  settings it names.

`period_arrays.py` and `period_lists.py` hold the rules for each form, in
their module docstrings. `Package.period_states()` gives the values each
period holds, as MF6 would see them (`period_state.py`).
