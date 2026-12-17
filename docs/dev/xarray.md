# xarray views

Components hold numpy arrays, typed rows, and dicts by period (see
[object model](object-model.md)), not xarray objects. flopy4 builds xarray
views from them on demand, and for period lists, reads them back.

## Packages

`Package.to_dataarray(name)` gives one griddata or period array field.
It's on the grid's dims: `(layer, row, col)` on DIS, `(layer, cell)` on
DISV, `(node,)` otherwise, or for a field along one axis, like DIS's
`delr`, that axis alone. A period array gets a leading `kper` dim, with
the values in effect in each period. A constant is filled out to its
shape, if the shape is known. If the model's discretization is known,
the array gets grid coordinates too: cell centres and sizes, the
`projection` grid mapping, and elevations (see
[grid coordinates](grid-coordinates.md)).

`Package.to_xarray()` gives a `Dataset` of the package's griddata, or else
its period arrays, each as `to_dataarray` gives it. For a list package, it
gives the period rows (`period_lists.py`):

- By default, densely: a variable per value column on `(kper, ...)`, with
  each row placed by its key. The key is a cellid (on the grid), a
  feature number (on that table's dim), or the package's own index. With
  `grid=True`, feature rows are placed on the grid by their cellid.
  Positions without a row hold a fill value.
- With `sparse=True`, a row per entry on an `entry` dim, with `kper`, the
  key and any keystring setting as coordinates. Rows without a single key
  (HFB, MVR, OC) only have this form.

A time series value is NaN, with the series' name in a `<name>_ts`
coordinate, and boundnames are a `boundname` coordinate. Two rows at one
position raise, unless `duplicates` says to sum them or keep the first
or last.

`Package.from_xarray(ds)` sets a list package's period data from either
form. Other packages can't be read back from xarray yet.

`Tdis.to_xarray()` gives `perlen`, `nstp` and `tsmult` on `kper`.

## Models and the simulation

`Simulation.to_xarray()` and `Model.to_xarray()` give a `DataTree`
(`attrs_xarray.attrs_to_datatree`), with a node per component holding its
scalar and array fields as given. A list of children is a node per child.

In the tree, period arrays are as given, not filled forward: the arrays
for the periods given, stacked on a `<name>_kper` dim. A period from a
time-array series is NaN, with the series' name in a `<name>_tas`
coordinate.

## The generic layer

`flopy4/attrs_xarray.py` converts any attrs instance to a `Dataset` or
`DataTree` and back, by its fields' types and metadata. `protocols.py`
defines the conversion protocols (`DatasetConvertible`,
`DataTreeConvertible`), and `mixins.py` implements them with
`attrs_xarray`. None of these know about MF6.

## Dask

A dask-backed array stays lazy through `to_dataarray` and `to_xarray`.

## The grid accessor

Importing `flopy4.mf6` registers a `.grid` accessor on xarray objects
(`accessor.py`), for selecting by cell, world coordinates and elevation.
See [grid coordinates](grid-coordinates.md).
