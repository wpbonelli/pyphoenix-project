# Testing

How the tests are organized, what they need, and how to run them. The
[code map](code-map.md#tests) says which file covers what.

## Layout

- `test/` holds tests of the generic layer (dimensions, IO registry,
  attrs to xarray) and of the docs examples.
- `test/mf6/` holds everything MF6-specific, a file per module or concern.
- `test/demo_*.py` are explorations kept as tests.
- `benchmarks/` is separate and opt-in (see
  [load benchmarks](load-benchmarks.md)).

## Kinds of test

- **Unit tests** build components in Python and check behaviour: most of
  `test/mf6/`.
- **Round trips** (`test_mf6_io_roundtrip.py`) load each model in the
  modflow-devtools test corpus, write it, reload it and compare. What each
  model writes is recorded in a snapshot, so any change to the writer's
  output shows in a diff.
- **Corpus loads** (`test_mf6_load_all_models.py`) load every model in the
  devtools registries, with a snapshot of what loaded.
- **Runs** run MF6 on what flopy4 writes: the docs examples
  (`test_examples.py`, comparing heads to `test/__compare__/`), external
  files, NetCDF parity with MF6's own export, and parallel runs (with
  `MF6_EXTENDED` set and an MPI build of MF6).
- **Codegen and sync** tests regenerate classes from DFNs and check them,
  including that generated classes carry what the converter needs from
  their DFNs (`test_mf6_routing.py`).

## What tests need

- **DFNs.** The `dfn_path` fixture looks in `$REPOS_PATH/modflow6`, then
  a `modflow6` checkout beside this repository, else downloads MF6's
  `develop` branch.
- **Models.** Corpus tests use the modflow-devtools model registries:
  `pixi run -e dev mf models sync`.
- **MF6.** Tests that run simulations need `mf6` on `PATH`, matching the
  synced classes. Some skip without it.

## Running

```shell
pixi run -e dev pytest test/mf6/test_mf6_period_lists.py   # one file
pixi run -e dev smoke                                      # all but `slow`
pixi run -e dev test                                       # everything
```

Both tasks run in parallel with pytest-xdist. `--smoke` comes from
modflow-devtools' pytest plugin and skips tests marked `slow`.

## Snapshots

Snapshots are syrupy JSON files in `test/mf6/__snapshots__/`, a file per
test case. When a change to one is intended, rerun the test with
`--snapshot-update` and commit the snapshot with the change, so the
diff shows what changed.

Some corpus models need DFN rules that only some MF6 versions have.
`test/mf6/conftest.py` deselects them when the synced classes lack the
rule, rather than skipping them, since syrupy fails a session on unused
snapshots.

## CI

`.github/workflows/ci.yml` runs lint, mypy and codespell; the full test
suite on Linux, macOS and Windows with Python 3.11 to 3.13 and MF6's
nightly build; the suite again after syncing to the latest MF6 release;
and the smoke tier of the benchmarks.
