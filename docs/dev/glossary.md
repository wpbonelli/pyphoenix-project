# Developer glossary

These are the terms flopy4's code and developer docs use. MF6's terms,
and the ones users meet, are in [concepts and terminology](../concepts.md).

## Terms

| Term | Meaning | MF6 or flopy3 equivalent |
|---|---|---|
| **DFN** | A definition file: the spec for one kind of input file, such as `gwf-wel`. flopy4 reads them through modflow-devtools. | DFN |
| **component** | A node in a simulation's tree: the simulation, a model, or a package. Each kind has one DFN and one class. | In MF6's IDM, "component" means a model type like `GWF`. |
| **`WorkspaceComponent`** | A component with a workspace directory: a simulation or a model. A model under a simulation uses the simulation's. | |
| **field** | An `attrs` field on a component or row class, one per DFN variable. | variable |
| **`ftype`** | A component's file type token in name files, such as `WEL6` | `ftype`, `mtype`, `exgtype`, `slntype` |
| **block** | A `BEGIN`/`END` section of an input file. A field's `block` metadata says which it's written in. | block |
| **griddata** | Arrays over the grid's cells, in a `GRIDDATA` block | |
| **period array** | An array given by period (RCHA's `recharge`, WELG's `q`), held as `{kper: array}` | |
| **list field**, **period list** | A field holding rows, and one holding rows by period (`stress_period_data`). See [list fields](list-fields.md). | `stress_period_data` |
| **`Item`**, **`Record`** | A row class for a list block, and its base. Generated as classes nested in the package. | recarray row |
| **`ItemTable`** | A list's rows held as numpy columns, each row a view | recarray |
| **`RowContext`** | What a row needs from its package to split its values into fields: cellid widths, dimension sizes, options set | |
| **keystring**, **union** | A list whose rows take different forms by a leading keyword, like OC's `SAVE` and `PRINT` rows. Each form has its own row class. | keystring |
| **control record** | The line before an array saying how it's given: `CONSTANT`, `INTERNAL`, `OPEN/CLOSE`, with `FACTOR` and `IPRN` | control record |
| **external file** | An array's or list's own file, named by `OPEN/CLOSE` | |
| **binding** | The row or option in one file that attaches a component to its parent: a `PACKAGES` row in a name file, or an `OBS6 FILEIN` option | |
| **provider**, **resolver** | A component that publishes dimensions (DIS, TDIS), and one that looks them up in the tree (every component). See [object model](object-model.md#dimensions). | |
| **`shared_dims`** | The dimensions a provider publishes beyond its own file | |
| **`DerivedDim`** | A dimension computed from fields, like `nodes = nlay * nrow * ncol` | |
| **mixin** | A hand-written class of methods that a generated class inherits. See [code generation](codegen.md#mixins). | |
| **sync** | `flopy4 mf6 sync`: regenerate the classes from an MF6 version's DFNs | `flopy.mf6.utils.generate_classes` |
| **sync contract** | `_contract.py`, recording the MF6 version, DFN commit and generated files | |
| **mixin gap** | A field a mixin method reads that the synced classes don't have | |
| **structure**, **unstructure** | Turn parsed file data into a component, and a component into plain data for a writer (`flopy4/mf6/converter/`) | |
| **`LoadContext`**, **`WriteContext`** | What a reader needs to know about where a file sits; how to write (formats, precision, external files) | |
| **layout** | How an MF6 file writes data down: blocks, keywords, arrays or lists, `CONSTANT`, `OPEN/CLOSE`. flopy4 keeps a loaded file's layout so a rewrite matches. | |
| **view** | Something computed from held data and not stored, like `to_xarray()` or `to_dataframe()` | |
| **fill forward** | A period with no block repeats the last one given | |
| **row**, **entry** | Row for any table; entry for an MF6 boundary row, as mf6io says | |
| **`kper`** | A 0-based stress period, as Python keys and xarray dims use. Files use 1-based `iper`. | `kper` |
| **registry corpus** | The MF6 test models in modflow-devtools' registry, used as test and benchmark input | |
| **materialize** | In benchmarks, read everything a load deferred | |
| **flopy3** | flopy 3.x, including its `flopy.mf6` | |
| **`Legacy`** | A flopy3 constructor keyword flopy4 still accepts, with a warning | |

## Acronyms

| Acronym | Meaning |
|---|---|
| MF6 | MODFLOW 6 |
| DFN | definition file |
| IDM | MF6's Input Data Model, which loads input into memory |
| MVP, MMP, GA | minimum viable product, minimum marketable product, general availability: flopy4's [milestones](map.md) |
| SRS, SDD | [software requirements specification](srs.md), [software design description](sdd.md) |
| DIS, DISV, DISU | structured, vertex and unstructured discretization |
| TDIS | time discretization |
| IMS, EMS | iterative and explicit model solution |
| GRB | binary grid file |
| HDS | binary head file |
| CBC | cell-by-cell budget file |
| ATS | adaptive time step utility |
| TS, TAS | time series, time-array series |
| TVK, TVS | time-varying hydraulic conductivity, time-varying storage |
| OBS | observations utility |
| NCF | model NetCDF utility |
| HPC | high performance computing utility |
| MVR | water mover |
| GNC | ghost-node correction |
| SSM | source and sink mixing |
| SPC, SPCA | stress package component, list-based and array-based |
| BMI, XMI | Basic Model Interface, and MF6's extended form of it |
| CF, UGRID | Climate and Forecast conventions, the unstructured grid conventions, both for NetCDF |
