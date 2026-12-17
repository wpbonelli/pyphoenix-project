# Testing

This page covers how the tests are organized, what they need, and how to
run them. The [code map](code-map.md#tests) says which file covers what.

## Layout

- `test/` has the tests of the generic modules (dimensions, the IO
  registry, attrs to xarray) and of the docs examples.
- `test/mf6/` has everything MF6-specific, about a file per module or
  concern.
- `test/demo_*.py` are explorations, kept as tests.
- `benchmarks/` is separate, and opt-in (see
  [load benchmarks](load-benchmarks.md)).

## What the tests do

Most of `test/mf6/` builds components in Python and checks what they do.
Beyond those:

- `test_mf6_io_roundtrip.py` loads each model in the modflow-devtools
  test corpus, writes it, loads it again and compares. A snapshot records
  what each model writes, so any change to the writer's output shows in a
  diff.
- `test_mf6_load_all_models.py` loads every model in the devtools
  registries, with a snapshot of what loaded.
- Some tests run MF6 on what flopy4 writes: the docs examples
  (`test_examples.py`, comparing heads to `test/__compare__/`), external
  files, NetCDF parity with MF6's own export, and parallel runs (with
  `MF6_EXTENDED` set and an MPI build of MF6).
- Codegen and sync tests generate classes from DFNs and check them.
  `test_mf6_routing.py` checks that the classes carry what the converter
  needs from their DFNs.

## What tests need

- DFNs: the `dfn_path` fixture looks in `$REPOS_PATH/modflow6`, then for
  a `modflow6` checkout beside this repository, and otherwise downloads
  MF6's `develop` branch.
- Models: the corpus tests use modflow-devtools' model registries
  (`pixi run -e dev mf models sync`).
- MF6: tests that run simulations need an `mf6` on `PATH` that matches the
  synced classes. Some skip without one.

## Running

```shell
pixi run -e dev pytest test/mf6/test_mf6_period_lists.py   # one file
pixi run -e dev smoke                                      # all but `slow`
pixi run -e dev test                                       # everything
```

Both tasks run in parallel with pytest-xdist. `smoke` passes `--smoke`,
from modflow-devtools' pytest plugin, which skips tests marked `slow`.

## Snapshots

Snapshots are syrupy JSON files in `test/mf6/__snapshots__/`, one per
test case. If you meant to change one, rerun the test with
`--snapshot-update` and commit the snapshot with the change, so the diff
shows what changed.

Some corpus models need DFN rules that only some MF6 versions have. If
the synced classes lack a rule, `test/mf6/conftest.py` deselects those
models' tests rather than skipping them, since syrupy fails a session on
unused snapshots.

## CI

`.github/workflows/ci.yml` runs lint, mypy and codespell; the full test
suite on Linux, macOS and Windows with Python 3.11 to 3.13 and MF6's
nightly build; the suite again after syncing to the latest MF6 release;
and the smoke tier of the benchmarks.
