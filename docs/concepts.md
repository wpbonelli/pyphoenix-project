# Concepts and terminology

flopy4 takes its words from MODFLOW 6 where it can. This page says what
they mean and how they map to MF6 and flopy3. Words used only in
flopy4's code are in the [developer glossary](dev/glossary.md).

## What a simulation is made of

| Term | Meaning | MF6 | flopy3 | flopy4 |
|---|---|---|---|---|
| **simulation** | The unit of work: one or more models, and how they're timed, solved and coupled | simulation, `mfsim.nam` | `MFSimulation` | `Simulation` |
| **model** | One simulated process on one grid, such as groundwater flow | model | `ModflowGwf` | `Gwf` |
| **package** | One input file's worth of a model or simulation, such as a stress or the grid | package | `ModflowGwfwel` | `Wel` |
| **utility** | A package that provides a capability rather than a hydrologic process, like observations or time-varying conductivity | utility | `ModflowUtlobs` | `Obs` |
| **exchange** | A connection between two models | exchange | `ModflowGwfgwf` | `Gwfgwf` |
| **solution** | The numerical solver for a set of models | solution, such as IMS or EMS | `ModflowIms` | `Ims` |

MF6 divides stress packages into two kinds. **Simple stress packages** (CHD, WEL,
DRN, RIV, GHB, RCH and EVT) can change their boundaries between periods.
**Advanced packages** (MAW, SFR, LAK and UZF) define their features once.

## Time

| Term | Meaning | MF6 | flopy3 |
|---|---|---|---|
| **stress period** | A division of a simulation's time. Period data is given by stress period. | stress period | stress period |
| **time step** | A division of a stress period that MF6 solves for | time step | time step, `kstp` |
| **`kper`** | A stress period's number in Python, starting at 0 | `iper` in a file | `kper`, also from 0 |
| **`iper`** | A stress period's number in an input file, starting at 1 | `iper` | |

So `stress_period_data={0: ...}` in Python writes `BEGIN PERIOD 1` in the file. MF6's
source also has a `kper`, which starts at 1. You'd only meet it reading the Fortran.

## How a package takes period data

MF6 has three **input forms**, plus the advanced packages' period blocks. flopy4
has a class for each form, since RCH and RCHA take different arguments. The file
type is the same (both are `RCH6`), and an option in the file says which form it
uses.

| Form | Option | Examples | flopy3 |
|---|---|---|---|
| **list-based** | none | `Wel`, `Chd`, `Rch` | `ModflowGwfwel`, `stress_period_data` |
| **layer array-based** | `READASARRAYS` | `Rcha`, `Evta` | `ModflowGwfrcha` |
| **grid array-based** | `READARRAYGRID` | `Welg`, `Chdg` | `ModflowGwfchdg` |

Once a block has been given, a period with no block carries on from the last one, in
every form. Blocks that are present behave differently, so changing a package's form
can change what your input means:

| Form | A new block | Not given in the block | An empty block |
|---|---|---|---|
| list-based, and MVR | replaces all entries | removed | clears all entries |
| layer array-based | replaces the arrays it names | keeps its value | doesn't turn anything off, so give a rate of zero |
| grid array-based | replaces the arrays it names | keeps its value, by position | clears all entries |
| advanced | changes only what it names | keeps its setting | changes nothing, so deactivate through settings |

## What a row refers to

| Term | Meaning | Addressed by | Stays the same across periods? |
|---|---|---|---|
| **feature** | A thing an advanced package defines once, such as an SFR reach, a lake, a multi-aquifer well or a UZF cell | its number, `ifno`, declared in PACKAGEDATA | yes |
| **list entry** | A row in a list-based period block | its position in that block | no |
| **grid entry** | A cell with a stress in a grid array-based block | its position among the block's cells with a value, in node order | no |
| **boundname** | A label on a row, enabled by `BOUNDNAMES` | not an address | see below |

Entry numbers can change meaning between periods. Boundary 2 can be one well in
period 1 and another in period 2, so MVR and SPC rows that use a number have to
match that period's order. If you insert, delete or reorder a period's rows, check
anything that refers to them by number.

A boundname isn't an ID. Several rows can share one, and a flow observation of a
boundname reports their sum.

A layer array has no entries at all. It has one value per vertical column of the
grid (`ncpl`), and nothing refers to one by number.

## Xarray

| Term | Meaning |
|---|---|
| **`to_xarray()`** | On a package, a `Dataset` of its arrays, or of its period list rows placed on the grid. With `sparse=True`, a list keeps a row per entry. On a model or simulation, a `DataTree` with a node per component, holding what was given. |
| **`from_xarray()`** | Sets a list package's period data from either form of its `to_xarray()`. |
| **`kper`** | The period dim of an array with a value for every period. In a table of rows, a coordinate saying which period each row is in. |
| **`entry`** | A sparse period list's row dim, with `kper` as a coordinate on it. |
| **`<name>_kper`** | The periods given for one period array, as in `recharge_kper`, in a model's or simulation's `DataTree`. Each array has its own, since each can be given in different periods. |

## Other terms you'll meet

| Term | Meaning | Note |
|---|---|---|
| **name file** | The file listing a simulation's or a model's components | Two words, as in mf6io. |
| **cellid** | A cell's address: layer, row and column on DIS, layer and cell on DISV, node on DISU | Written from 1 in a file. |
| **user node**, **reduced node** | A cell's number counting every cell, and counting only cells left in the grid by `IDOMAIN` | Inputs use user nodes. |
| **`x_world`**, **`y_world`** | A cell's coordinates after the grid's origin and rotation are applied. `x` and `y` are local to the grid. | MF6 gives `XORIGIN`, `YORIGIN` and `ANGROT`. flopy3 calls local coordinates "model coordinates". |
