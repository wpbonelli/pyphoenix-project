# List fields

How DFN `list` fields (package data, connection data, period blocks and
other tabular input) are represented.

## Representation

A list field is a list of typed rows. Each row is an `Item` (`item.py`),
an attrs class generated from the DFN's record and nested in the package
class. A keystring (union) list has one row class per keyword.

```python
class Chd(Package):
    @attrs.define
    class StressPeriodData(Item):
        cellid: tuple[int, ...] = cellid_()
        head: Union[float, TimeSeriesRef] = double(time_series=True)
        aux: tuple[Union[float, TimeSeriesRef], ...] = array(
            default=(), shape=("auxiliary",), time_series=True, optional=True
        )
        boundname: Optional[str] = string(
            default=None, empty_is_none=True, optional=True, when="boundnames"
        )

    _stress_period_data: Optional[dict[int, list[StressPeriodData]]] = list_(
        alias="stress_period_data", block="period", fill_forward=True, ...
    )
```

| Kind | Example | Python type | Row type |
|---|---|---|---|
| list block | LAK package data | `Optional[list[Item]]` | record |
| period block, tabular | CHD period | `Optional[dict[int, list[Item]]]` | record |
| period block, keystring | OC period | `Optional[dict[int, list[Item]]]` | union of row classes |
| period block, flag | STO period | `Optional[dict[int, str]]` | `str` |

Period blocks are keyed by the 0-based period, and a period not given
carries on from the last one given (see
[period data](object-model.md#period-data)).

## Storage

A tabular list's rows can be held as columns in an `ItemTable`
(`item_table.py`): a numpy array per field, like flopy3's recarrays. It's
still a list of Items; each row is a view onto the columns. A list block
loads by the fastest reader its rows allow, each falling back to the
next:

1. `read_rows`: numbers only, by column, with numpy;
2. `Item.from_rows`: a layout planned once per row length;
3. `Item.from_tokens`: a row at a time.

Big blocks are almost always numbers only, so most rows never become
Python objects unless they're used.

## Row counts

Dimensions that count rows (`nlakes`, `maxbound`, `nper`) follow the
lists. A dimension is either computed (CHD's `maxbound` property) or a
field the package keeps in step with its list (`Package._sync_dims`),
including after the list is changed in place. An exact dimension takes the
row count; a bounded one (`<=maxats`) is the user's, and is only checked.
Assigning a dimension that disagrees with its list raises.

## Input

`Package._coerce_item_list` accepts:

- Items;
- tuples or lists, positional (`Item.from_values`);
- dicts, by column name;
- a dict of lists, one per column.

Union rows go to their row class by keyword token, or by a `"keyword"` key
in a dict. A row with a field an option turns on (a boundname) sets that
option.

## Row layout

Reading a file row and building an item from a Python tuple are the same
problem: splitting a sequence of values into fields. Only the per-field
conversion differs (file tokens are text and 1-based, Python values typed
and 0-based). So both share one layout, and values are never sniffed: as
in MF6, every width comes from the package's context. The exception is a
union, whose row class its own tokens choose: a keyword row by its
keyword; OBS's `id` (cellid, index or string) by whether its first token
is a number.

Fields are walked in order:

1. **Each field takes its width.** A scalar takes 1, a cellid its grid's
   `ncelldim`, a dimension-sized array its dimensions' value (aux by
   `auxiliary`, GNC `cellidsj` by `numalphaj`, EVT `pxdp` by `nseg-1`).
2. **Flat or tupled** (Python input only). If the next value is a
   sequence (not a `str`) or `None`, it's the whole field. Otherwise the
   field takes its width in scalars, so `((0, 2, 3), 1.0)` and
   `(0, 2, 3, 1.0)` are both a CHD row.
3. **The last field**, if its width varies by row, takes the rest, less a
   boundname if there is one. Only the last field may vary by row.
4. **A boundname is present if and only if `boundnames` is set** (the
   field's `when`). Reading a file, this is strict. For Python input, a
   row with exactly one more value than the layout allows has a boundname,
   and the package sets the option. Any other surplus is an error.
5. **An optional untagged group** (EVT's `petm0`) is present if its
   option is set (`SURF_RATE_SPECIFIED`), else by the value count.

The context is a `RowContext` (`item.py`): `ncelldim` per grid, dimension
sizes, and the options set. A package built before it's attached to a
model doesn't know `ncelldim`; the width is then inferred from the value
count if it's the only unknown, and an ambiguous row raises, asking for
the cellid as a tuple or for the package to be attached first.

## Views

- `Package.to_dataframe()` and `from_dataframe()` give and take stress
  period data as a tidy DataFrame with a `kper` column.
- `Package.to_xarray()` gives period lists as a dataset, dense on the
  grid or with `sparse=True` a row per entry (see [xarray](xarray.md)).

## Why rows

Rows rather than a column per field:

- The DFN describes rows, and so does MF6's input. Columns are a view,
  and `ItemTable` gives columnar storage for speed behind the row
  interface.

Rows rather than a DataFrame:

1. Keystring rows don't fit a DataFrame without `None`/`NaN` columns.
2. `list.append`, `item.field = value` and comprehensions are idiomatic
   for editing a few rows; `pd.concat` and `.loc` aren't.
3. A typed list can be checked statically; a DataFrame can't.
4. One pattern in codegen and the converter for every row type.

DataFrames are a view and an accepted input.
