# FloPy 4 software design description (SDD)

Why flopy4 is built the way it is, against the [requirements](srs.md).
How it's built is in the pages linked from each section; start with the
[architecture](architecture.md).

## What drives the design

flopy4's main use cases are creating, changing, running and inspecting
MODFLOW 6 simulations, so it offers an object model with a class per MF6
component. Three requirements shape it:

1. **A tree.** A simulation is a hierarchy: models under the simulation,
   packages under models, subpackages under packages. Both the
   specification (what may attach to what) and the data are trees.
2. **Self-describing.** A component's class gives both its specification
   and its data, readable by people and programs (FUNC-13).
3. **Following MF6.** The classes are generated from MF6's definition
   files (FUNC-12) and can be regenerated for another MF6 version
   (FUNC-9, FUNC-10).

## Typed classes, xarray views

[imod-python](https://github.com/Deltares/imod-python) keeps a package's
fields in an `xarray.Dataset` and its children in a dictionary, with
structural checks in a separate validation step. flopy4 follows it in
using xarray for array data and offering dictionary-style access to
children, but defines components as typed `attrs` classes and builds
`Dataset`s and `DataTree`s on demand:

```python
@attrs.define(kw_only=True, slots=False)
class Ic(Package):
    strt: FloatArrayLike = array(block="griddata", shape=("nodes",), layered=True, ...)

ic = Ic(strt=1.0)
ds = ic.to_xarray()
```

- IDEs and type checkers see each component's fields, so many invalid
  arrangements show before run time.
- The field definitions are the runtime schema. The converter, writer and
  xarray views all read the same metadata, generated from the DFNs, and
  no DFN is read at load or write time.
- Rows of tabular input are typed objects rather than columns, since MF6's
  input and the DFNs describe rows and some rows take several forms. See
  [list fields](list-fields.md).

Tree structure, dimension resolution and xarray conversion are each a
separate protocol or mixin, rather than one class decorator doing all of
them implicitly. See [object model](object-model.md).

## Generated code, hand-written behaviour

Every field comes from a DFN. Hand-written behaviour (grid conversion,
running, output) lives in method-only mixins the generated classes
inherit, and a sync-time check reports when a mixin reads a field an
MF6 version doesn't have. Changes to a component's shape go through the
DFN or the generator, never a hand edit. See
[code generation](codegen.md).

## Input as given

A component holds input as the user gave it or the file wrote it: sparse
period blocks, layered arrays, constants, external files. Dense and
gridded forms are computed views. This keeps loading cheap, keeps a
rewrite close to the original file, and avoids deciding what MF6 would
compute from input it alone interprets. Loading records how a file wrote
its arrays and lists, so writing reproduces it.

## A tree resolved lazily

Components can be built top-down, bottom-up, or alone and attached later
(FUNC-6). So dimensions, names and references are looked up through the
tree when needed rather than cached, and checked eagerly only where data
enters. A full check that every array can resolve its shape runs before a
simulation is written.

## IO at the boundary

Formats don't shape the object model (NFR-5). Reading and writing are
three layers:

1. **Unified IO** (`flopy4/uio.py`), adapted from astropy: a registry of
   load and write functions by component class and format, behind
   `Component.load` and `write`.
2. **Conversion**: components to and from plain Python data, the same for
   every format.
3. **Serialization**: a lark parser and jinja writer for MF6's text
   format, plus JSON and TOML.

See [reading and writing](io.md).

## Spatial data through xarray

Grids, coordinates and NetCDF build on xarray's extension points: custom
indexes and accessors. Structured grids index cell centres with their
edges; vertex and unstructured grids use xugrid's UGRID support. NetCDF
input follows MF6's NetCDF format and CF conventions. See
[xarray](xarray.md) and [grid coordinates](grid-coordinates.md).
