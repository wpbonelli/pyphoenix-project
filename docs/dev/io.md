# Reading and writing

This page goes through how MF6 input files become components, and back.
The [architecture](architecture.md) has the overview.

## Formats and the IO registry

`Component.load` and `Component.write` look up a function by format in
the registry in `flopy4/uio.py`. `flopy4/mf6/__init__.py` registers three
formats for every component:

| format | load | write |
|---|---|---|
| `mf6` (default) | `codec.load`, then `structure_component` | `unstructure`, external files, then `codec.dump` |
| `json`, `toml` | `structure` | `unstructure`, materialized |

To add a format, register a loader and a writer for it.

## Reading

### Parsing

`codec/reader/` parses files with lark, with one of two kinds of grammar:

- The basic grammar (`grammar/basic.lark`) reads every MF6 file. It knows
  blocks, lines, tokens and comments, and nothing about any component.
  Values stay text, for the converter to type from the class. A run of
  number-only lines is one `NUMBERS` token, and a run of lines with words
  one `RECORDS` token, so a big block doesn't cost a Python object per
  value. Files of 16 MB or more are memory-mapped.
- A typed grammar (`grammar/generated/<component>.lark`), generated at
  sync from a component's DFN, gives typed values.
  `codec.loads(text, component="gwf-wel")` uses one. Loading a simulation
  doesn't yet: it uses the basic grammar, and `benchmarks/test_parse.py`
  compares the two.

The basic parser gives `{BLOCK_NAME: rows}`, with repeating blocks (period
blocks) kept by their header.

### Structuring

`structure_component(raw, cls, context)`, in
`converter/ingress/structure.py`:

1. reads the blocks in the class's order, options and dimensions first,
   since later blocks depend on them (aux names, which optional columns
   are present, the package's own dimensions);
2. sends each row to the field whose key it starts with, or else to the
   block's untagged field (`spec.block_keys`);
3. reads arrays by their control records (`CONSTANT`, `INTERNAL`,
   `OPEN/CLOSE`, with `FACTOR`, `IPRN` and `(BINARY)`), layered or not,
   shaped by the dimensions in scope;
4. reads lists, inline or from their own files, text or binary, into
   typed rows (see [list fields](list-fields.md));
5. records how the file wrote each array and list in the component's
   `write_context`, so writing it again does the same;
6. loads the children named by the file's binding rows
   (`converter/binding.py`): a name file's `PACKAGES` rows, a model list,
   `FILEIN` options.

Where one file type has two classes (`CHD6` is `Chd` or `Chdg`), the
loader looks for `READASARRAYS` or `READARRAYGRID` in the file's options
to choose.

A `LoadContext` (`load_context.py`) is passed down the tree. It has the
simulation workspace, which every relative path resolves against as in
MF6, the grid dimensions in scope, the parent's class, and the models an
exchange connects.

`Package.load(path, dims=...)` loads a package on its own. With no grid
package to provide its dimensions, it takes them as an argument.

## Writing

### Unstructuring

`converter/egress/unstructure.py` turns a component into
`{block: values}`. It groups fields by their `block` metadata, turns
children into name file rows and `FILEIN` options, and writes a period
block for each period given. `annotate_arrays` then adds what the writer
needs to know about each array and list: whether it's layered, its
control record, and its file, if it has one.

Before writing, a package syncs its row-count dimensions, and checks its
period keys, time series and observation references, and its keys
(`keys.py`): that a feature number exists, or that an MVR row names real
packages. Each check raises on input MF6 would reject.

### External files

`external.py` writes arrays and lists to their own files, text or
binary, before opening the component's own file. A `write_session` spans
a whole `write()`, so if two components name the same file, it checks
they hold the same values.

### Rendering

`codec/writer/` renders blocks with jinja templates
(`templates/blocks.jinja`) and filters that format values, arrays and rows
(`filters.py`). By default floats are written lossless: the shortest text
that reads back as the same value.

### WriteContext

A `WriteContext` (`write_context.py`) says how to write: float precision,
the arrays' control record (`constant`, `internal`, `open/close`,
`binary`), list files, NetCDF, strictness, and settings for single arrays
(`ArrayIO`) and lists (`ListIO`). A component takes each setting from the
first of these that sets it:

1. the `write()` argument;
2. the innermost `with WriteContext(...)` block;
3. its own `write_context` (set by loading, or by the user);
4. its ancestors' `write_context`s, for whole-write settings only.

## NetCDF

`netcdf.py` builds MF6 NetCDF input datasets for a model's griddata and
period arrays, written when `use_netcdf` is set. `NetCDFModel` and its
parts are pydantic models over the package specs.
`utils/netcdf_postprocess.py` gives MF6's own NetCDF output the CF and
CRS attributes flopy4 writes.

## Output

`utils/heads_reader.py` and `utils/cbc_reader.py` read MF6's binary head
and budget files into xarray, with grid coordinates from the binary grid
file. After a run, a GWF model's `output` gives them.
