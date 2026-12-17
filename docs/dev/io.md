# Reading and writing

How MF6 input files become components and back. The
[architecture](architecture.md) page has the overview; this one goes
through each stage.

## Formats and the IO registry

`Component.load` and `Component.write` dispatch by format through the
registry in `flopy4/uio.py`. `flopy4/mf6/__init__.py` registers three
formats for every `Component`:

| Format | Load | Write |
|---|---|---|
| `mf6` (default) | `codec.load`, then `structure_component` | `unstructure`, external files, then `codec.dump` |
| `json`, `toml` | `structure` | `unstructure`, materialized |

To add a format, register a loader and a writer for it.

## Reading

### Parsing

`codec/reader/` parses a file with lark. Two kinds of grammar exist:

- **Basic** (`grammar/basic.lark`): one grammar for every MF6 file. It
  knows blocks, lines, tokens and comments, and nothing about any
  component. Every value stays text; the converter types it from the
  class. Numbers-only lines are kept as one `NUMBERS` token and lines of
  words as one `RECORDS` token, so big blocks don't cost a Python object
  per value. Files of 16 MB or more are memory-mapped.
- **Typed** (`grammar/generated/<component>.lark`): a grammar per
  component, generated at sync from its DFN, giving typed values.
  `codec.loads(text, component="gwf-wel")` uses it. Loading a simulation
  uses the basic grammar; the typed one is measured against it in
  `benchmarks/test_parse.py`.

The basic parser returns `{BLOCK_NAME: rows}`, with repeating blocks (a
period block) kept with their header.

### Structuring

`converter/ingress/structure.py`, `structure_component(raw, cls, context)`:

1. Reads blocks in the class's schema order, options and dimensions
   first, so later blocks can use them: aux names, which optional columns
   are present, the package's own dimensions.
2. Sends each row to the field whose key it starts with, else to the
   block's untagged field (`spec.block_keys`).
3. Reads arrays from their control records (`CONSTANT`, `INTERNAL`,
   `OPEN/CLOSE`, with `FACTOR`, `IPRN`, `(BINARY)`), layered or not,
   shaped by the dimensions in scope.
4. Reads lists inline or from their own files, text or binary, into typed
   rows (see [list fields](list-fields.md)).
5. Records how the file wrote each array and list in the instance's
   `write_context`, so writing it again reproduces the layout.
6. Resolves the rows naming children ("bindings", `converter/binding.py`):
   a name file's `PACKAGES` rows, a model list, `FILEIN` options. Each
   child is loaded the same way.

Where one file type has two classes (`CHD6` is `Chd` or `Chdg`), the
loader peeks at the file's options for `READASARRAYS` or `READARRAYGRID`.

A `LoadContext` (`load_context.py`) travels down the tree: the simulation
workspace (every relative path resolves there, as in MF6), the grid
dimensions in scope, the parent's class, and the models an exchange
connects.

`Package.load(path, dims=...)` loads a lone package, with dimensions
given since there's no grid package to provide them.

## Writing

### Unstructuring

`converter/egress/unstructure.py` turns a component into
`{block: values}`:

- groups fields by their `block` metadata;
- turns child components into name file rows and `FILEIN` options;
- slices period data by period, a block for each period given;
- wraps arrays and lists with what the writer needs (`annotate_arrays`):
  layering, the control record to use, files to write.

Before a package is written, it syncs its row-count dimensions and
checks its period keys, time series and observation references, and its
primary and foreign keys (`keys.py`: a feature number exists, an MVR row
names real packages). Each check raises on what MF6 would reject.

### External files

`external.py` writes arrays and lists that go to their own files, text or
binary, before the component's own file is opened. A `write_session`
spans one `write()` call tree and tracks these files, so components that
name the same file are checked to hold the same values.

### Rendering

`codec/writer/` renders blocks with jinja (`templates/blocks.jinja`) and
filters (`filters.py`) that format values, arrays and rows. Floats are
written lossless by default: the shortest text that reads back as the
same value.

### WriteContext

`write_context.py` holds how to write: float precision, the array control
record (`constant`, `internal`, `open/close`, `binary`), list files,
NetCDF, strictness, and settings per array (`ArrayIO`) and per list
(`ListIO`). A component resolves its settings from, highest first:

1. the `write()` argument;
2. the innermost `with WriteContext(...)` block;
3. its own `write_context` (set by loading, or by the user);
4. its ancestors' `write_context`s, for whole-write settings only.

## NetCDF

`netcdf.py` builds MF6's NetCDF input datasets (`NetCDFModel`, pydantic
models over the package specs) for a model's griddata and period arrays,
written when `use_netcdf` is set. `utils/netcdf_postprocess.py` brings
MF6's own NetCDF output in line with flopy4's CF and CRS attributes.

## Output

`utils/heads_reader.py` and `utils/cbc_reader.py` read MF6's binary head
and budget files into xarray, with grid coordinates from the binary grid
file. A GWF model's `output` property exposes them after a run.
