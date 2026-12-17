# FloPy 4 software design description (SDD)

This document says why flopy4 is built the way it is, with reference to
the [requirements](srs.md). How it's built is in the pages each section
links to, starting with the [architecture](architecture.md).

## What drives the design

flopy4's main use cases are creating, changing, running and inspecting
MODFLOW 6 simulations, so it offers an object model with a class per MF6
component. Three requirements shape it:

1. The object model is a **tree**. A simulation has models, models have
   packages, and packages can have subpackages. The specification (what
   may attach to what) and the data are both trees.
2. It's **self-describing**. A component's class gives both its
   specification and its data, to people and programs (FUNC-13).
3. It **follows MF6**. The classes are generated from MF6's definition
   files (FUNC-12), and can be regenerated for another MF6 version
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
  arrangements show up before run time.
- The fields are the runtime schema. The converter, the writer and the
  xarray views all read the same metadata, generated from the DFNs, and
  no DFN is read at load or write time.
- Rows of tabular input are typed objects, not columns, since MF6's input
  and the DFNs describe rows, and some rows take several forms. See
  [list fields](list-fields.md).

The tree, dimension resolution and xarray conversion each have their own
protocol or mixin, rather than one class decorator handling them all
implicitly. See [object model](object-model.md).

## Generated code, hand-written behaviour

Every field comes from a DFN. Hand-written behaviour (grid conversion,
running, output) is in mixins with methods only, which the generated
classes inherit. Sync reports a mixin that reads a field an MF6 version
doesn't have. A change to a component's fields goes through the DFN or
the generator, never a hand edit. See
[code generation](codegen.md).

## Input as given

A component holds input as the user gave it or the file wrote it: sparse
period blocks, layered arrays, constants, external files. Dense and
gridded forms are computed views. Loading also records how a file wrote
its arrays and lists, so a loaded simulation writes out much as it came
in.

## A tree resolved lazily

Components can be built top-down, bottom-up, or alone and attached later
(FUNC-6). So dimensions, names and references are looked up through the
tree when they're needed, not cached, and checked eagerly only where data
enters. Before a simulation is written, flopy4 checks that every array
can resolve its shape.

## IO at the boundary

Formats don't shape the object model (NFR-5). Reading and writing have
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

Grids, coordinates and NetCDF build on xarray's extension points, custom
indexes and accessors. A structured grid's index has cell centres and
their edges, and vertex and unstructured grids use xugrid's UGRID
support. NetCDF input follows MF6's NetCDF format and the CF
conventions. See
[xarray](xarray.md) and [grid coordinates](grid-coordinates.md).
