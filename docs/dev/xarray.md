# xarray views

Components hold numpy arrays, typed rows and dicts by period (see
[object model](object-model.md)). xarray objects are built from them on
demand, and for period lists can be read back. This page says what each
method gives.

## Packages

`Package.to_dataarray(name)` gives one griddata or period array field:

- shaped on the grid's dims, `(layer, row, col)` for DIS,
  `(layer, cell)` for DISV, `(node,)` otherwise; a field along one axis,
  like DIS's `delr`, on that axis alone;
- a period array with a leading `kper` dim, holding the values in effect
  in each period (filled forward);
- a constant filled to its shape, if the shape is known;
- with grid coordinates when the model's discretization is known: cell
  centres, cell sizes, the `projection` grid mapping and the elevations
  (see [grid coordinates](grid-coordinates.md)).

`Package.to_xarray()` gives a `Dataset`:

- of its griddata fields, or else its period array fields, each from
  `to_dataarray`;
- for a list package, of its period rows (`period_lists.py`):
  - dense by default: a variable per value column on `(kper, <key dims>)`,
    where the key is the rows' cellid (the grid), a feature number (that
    table's dim), or the package's own index. `grid=True` places feature
    rows on the grid through their cellid. Unset positions hold a fill
    value.
  - `sparse=True`: a row per entry on an `entry` dim, with `kper`, the key
    and any keystring setting as coordinates. Rows without a single key
    (HFB, MVR, OC) have only this form.
  - A time series value is NaN, its series named in a `<name>_ts`
    coordinate; boundnames are a `boundname` coordinate.
  - Two rows at one position raise unless `duplicates` says to sum them
    or keep the first or last.

`Package.from_xarray(ds)` sets a list package's period data from either
form. Other packages don't read back from xarray yet.

`Tdis.to_xarray()` gives `perlen`, `nstp` and `tsmult` on `kper`.

## Models and the simulation

`Simulation.to_xarray()` and `Model.to_xarray()` give a `DataTree`
(`attrs_xarray.attrs_to_datatree`): a node per component, holding that
component's scalar and array fields as given. A child list becomes one
node per entry.

Period arrays in the tree are as given, not filled forward: one array per
period given, stacked on a `<name>_kper` dim. A period from a time-array
series is NaN, its series named in a `<name>_tas` coordinate.

## The generic layer

`flopy4/attrs_xarray.py` converts any attrs instance to a `Dataset` or
`DataTree` and back, from its fields' types and metadata. `protocols.py`
names the conversion contract (`DatasetConvertible`,
`DataTreeConvertible`) and `mixins.py` implements it on top of
`attrs_xarray`. None of these know about MF6.

## Laziness

A dask-backed array stays lazy through `to_dataarray` and `to_xarray`.

## The grid accessor

Importing `flopy4.mf6` registers a `.grid` accessor on xarray objects
(`accessor.py`) for selection by cell, world coordinates and elevation.
See [grid coordinates](grid-coordinates.md).
