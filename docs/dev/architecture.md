# Architecture

flopy4 is an object model for MODFLOW 6 input, generated from MF6's
definition files (DFNs). It reads and writes MF6's input files, and gives
views of the data as xarray. Below are its layers and how data moves
between them. The [code map](code-map.md) says where each layer lives.

## Layers

```text
  MF6 DFNs (via modflow-devtools)
      |
      |  flopy4 mf6 sync
      v
  generated classes  <---  base classes, field specs (component.py, package.py, spec.py)
  (gwf/, gwt/, utl/, ...)  <---  hand-written mixins (*_methods.py)
      |
      +--> converter (structure / unstructure) <--> codec (lark reader, jinja writer) <--> MF6 files
      |
      +--> xarray views (to_xarray, period lists, .grid accessor) --> NetCDF input
      |
      +--> flopy3 adapters (plotting, export)
```

From the bottom up:

1. The base classes (`Component`, `Package`, `Model`) and the field
   helpers in `flopy4/mf6/spec.py` (`array`, `list_`, `child`, `keyword`,
   ...). Each helper makes an `attrs` field whose metadata holds what the
   rest of the code needs from the DFN: the block, the shape, whether it's
   optional, layered, a time series, and so on.
2. The generated classes, one per MF6 component with a field per DFN
   variable. `flopy4 mf6 sync` writes them, and they're never edited by hand.
   A list block's row type is a nested class (`Wel.StressPeriodData`).
3. Mixins: hand-written methods the generated classes inherit, like grid
   conversion on DIS, `run` on a simulation and `output` on a GWF model.
   Mixins have methods only. Every field comes from a DFN.
4. The converter, which turns a parsed file into a component
   (`structure`) and a component into plain data for a writer
   (`unstructure`). Its only schema is the generated classes. No DFN is
   read at load or write time.
5. The codec, which reads text with a [lark](https://lark-parser.readthedocs.io)
   grammar for MF6's block format, and writes it with jinja templates.
6. Views and adapters: xarray datasets and trees, the `.grid` accessor for
   spatial selection, NetCDF input, and adapters that hand components to
   flopy3 for plotting and export.

Two modules under `flopy4/`, not `flopy4/mf6/`, know nothing about MF6:
`dimensions.py`, for how a component finds its dimensions in the tree,
and `uio.py`, a registry of load and write functions by class and
format.

## Design choices

- Classes are typed and generated. A component's fields are its schema,
  so IDEs, type checkers and the converter all read the same thing.
  imod-python, by contrast, keeps a package's fields in an
  `xarray.Dataset`. flopy4's arrays are still numpy or xarray values, and
  it builds xarray views on demand.
- Classes follow the MF6 version. Users can sync to the MF6 version they
  run. Anything version-specific belongs in the DFNs, so a fix the classes
  need is a DFN or codegen fix, not a hand edit.
- A component holds input as given: what the user gave or the file said,
  in MF6's terms, like sparse period blocks, layered arrays and list rows.
  Dense and gridded forms are computed views. Loading also records how a
  file wrote its arrays (constant, internal, external), so writing it
  again reproduces them.
- The tree is resolved lazily. Components can be built in any order and
  attached later, so dimensions and names are looked up through the tree
  when they're needed, and checked eagerly only where data enters.

## Data flow

### Building

```python
sim = Simulation(name="s", tdis=Tdis(...), models=[Gwf(dis=Dis(...), ...)])
```

`attrs` runs each field's converter and validator, and child fields
attach their values to the parent (`spec.child`). A package converts list
input to typed rows, and broadcasts griddata if it knows its dimensions
yet. See [object model](object-model.md).

### Loading

`Simulation.load(path)` goes through the IO registry (`uio.py`) to
`_load_mf6` in `flopy4/mf6/__init__.py`:

1. `codec.load` parses the file into blocks of rows of text.
2. `structure_component` (`converter/ingress/structure.py`) maps blocks to
   the class's fields, reads arrays and lists, inline or from their own
   files, and builds the component.
3. Name file rows name child files, and each child loads the same way. A
   `LoadContext` passed down the tree knows the simulation workspace and
   the grid's dimensions.

See [reading and writing](io.md).

### Writing

`Simulation.write()` first checks that every array can resolve its
shape. Then each component, parent before children, works out its
`WriteContext` and:

1. turns its fields into blocks of plain values (`unstructure`), a block
   per period given, and its children into name file rows;
2. writes arrays and lists that go to their own files (`external.py`);
3. renders the blocks to text (`codec.dump`).

### Viewing as xarray

`Package.to_xarray()` gives a `Dataset` of griddata or period arrays, or of
period list rows placed on the grid. `Simulation.to_xarray()` and
`Model.to_xarray()` give a `DataTree`. See [xarray](xarray.md) and
[grid coordinates](grid-coordinates.md).

### Syncing

`flopy4 mf6 sync` fetches an MF6 version's DFNs and generates classes
and grammars into a staging directory. If they all import, it swaps them
in and records the version in `_contract.py`.
See [code generation](codegen.md).
