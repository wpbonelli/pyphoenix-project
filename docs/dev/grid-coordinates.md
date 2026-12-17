# Grid coordinates and selection

How grid arrays carry coordinates, how rotation is represented, and how
spatial selection works. The user's view is the
{doc}`selection guide <../examples/selection>`. The code is in
`flopy4/mf6/utils/grid.py`, `utils/vertical.py`, `utils/crs.py` and
`accessor.py`.

## Framing

Grid geometry stays in the grid's own frame, and world coordinates are an
overlay:

- `x` and `y` are 1-D, on `col` and `row`, and always indexed, rotated or
  not.
- Rotation lives in the CRS, or without one in grid mapping metadata, not
  in the coordinate values.
- World coordinates of a rotated grid are derived, 2-D and not indexed.

This is CF's `rotated_latitude_longitude` pattern (1-D coordinates in the
rotated frame, a `grid_mapping` variable for the transform, 2-D auxiliary
coordinates in the world frame). It's also what MF6 writes for a rotated
grid: zero-based local x and y, and the CRS wrapped in a derived projected
CRS that encodes `xorigin`, `yorigin` and `angrot`.
`StructuredGrid._structured_dataset` does the same with `wrap_rotated_crs`.

So `x` and `y` are always in the grid's CRS: world coordinates when the
grid isn't rotated, local and zero-based when it is.

## Coordinates on a DIS array

| Coordinate | Dims | Index | Rotated | Not rotated |
|---|---|---|---|---|
| `x` | `col` | `CellIndex` | local, zero-based | world |
| `y` | `row` | `CellIndex` | local, zero-based | world |
| `dx`, `dy` | scalar if uniform, else `col`, `row` | none | cell sizes (`dy` negative) | same |
| `projection` | scalar | none | grid mapping | grid mapping |
| `x_world`, `y_world` | `(row, col)` | none | from `to_world` | left out (same as `x`, `y`) |
| `z` | `(layer, row, col)` | none | cell centre elevation | same |
| `z_top`, `z_bot` | `(layer, row, col)` | none | cell top and bottom | same |

- `projection`'s attributes are `xorigin`, `yorigin` and `angrot`, plus
  `crs_wkt` and `grid_mapping_name` with a CRS. Gridded variables name it
  in their `grid_mapping` attribute.
- The z coordinates come from `top` and `botm`, or from the binary grid
  file for heads and budgets (`vertical.z_coords`). DISV arrays get the
  same on `(layer, cell)`. One-layer arrays such as RCHA's don't get them
  unless the model has one layer, since their layer depends on `irch`.
- Top and bottom are two coordinates rather than CF's `z_bnds`, since a
  coordinate can only use its array's own dims. They follow `isel` and
  `sel` for free.

DISV and DISU grids use xugrid's UGRID topology instead of `CellIndex`.

## Selection

### `CellIndex`

A `PandasIndex` over cell centres that also keeps each cell's edges,
built by `index_xy`.

- `sel` without `method` gives the cell containing the point. A point on
  an edge goes to the lower-numbered cell (west, north), as in flopy3.
  Points outside raise `KeyError`. Edges are widened by a tolerance (a
  billionth of the axis's extent) so rounding from rotation doesn't push a
  point out.
- With `method=` or a slice, selection is by centre, as with
  `PandasIndex`.
- It survives `isel`, pickling, copying, chunking and arithmetic on the
  same grid. Aligning grids with a cell at the same centre but different
  edges raises.

Not `pd.IntervalIndex`, which prints and plots as intervals, doesn't
serialize to netCDF, and has no `method="nearest"`. Not plain float
centres, where the nearest centre can be a neighbouring cell when cell
sizes vary.

### World coordinates

`.grid.sel_world(x, y)` on a rotated grid converts world x and y to local
(`to_local`), then calls `sel`, so it gets containment from `CellIndex`.
It takes scalars or points, not slices: a world box isn't a local box on a
rotated grid. Mask on `x_world` and `y_world` instead.

### Elevation

In one vertical column (the cells at one `(row, col)`, or one DISV
`cell`, through all layers) layers don't overlap, so at most one cell
contains an elevation. So with x and y, z picks one cell; z alone gives
one cell per column, a horizontal slice.

| Accessor method | Does |
|---|---|
| `.grid.sel(..., z=...)` | `sel` on the other indexers, then the layer containing z; raises where there's none |
| `.grid.sel_world(x, y, z=None)` | world x and y, then the layer containing z |
| `.grid.sel_z(z)` | the containing layer per column; NaN above the top or below the bottom |
| `.grid.mask_z(zmin, zmax, how=...)` | a boolean for `where`: cells overlapping, within, or centred in a range |

- A z on an interface goes to the upper layer, as in flopy3. The model
  top and bottom are inclusive.
- Selection is geometric: inactive cells are found like any other.
- z is in model length units, with no vertical CRS.

z has no index: `sel` passes each keyword to the index owning that
coordinate, and xarray merges each index's result separately, so a z
index can't combine with x and y into one cell. The accessor does it in
two steps instead.
