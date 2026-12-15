"""
Result check: MF6 gives the same results for a model as flopy4 writes it as
for the original files.

Run with `pixi run -e dev results`, or `results-all` to include the models that
take MF6 minutes to run, as before a release. The file's name keeps it out of
the default test run, since it runs MF6 twice for each model. Both runs use the
`mf6` on the path, which should be the nightly build, as the MF6 classes are
generated from MF6's develop branch.
"""

import subprocess
from pathlib import Path

import pytest
from modflow_devtools.models import copy_to

from flopy4.mf6.simulation import Simulation

from .test_mf6_load_all_models import KNOWN_PASSING

# `_dev` models use DEV_ options, which loading skips
MODELS = sorted(m for m in KNOWN_PASSING if not m.startswith("mf6/large/") and "_dev" not in m)

# cause -> models whose rewrite gives different results
RESULTS_DIFFER: dict[str, set[str]] = {
    "an empty period block that ends a time-array series is dropped": {
        "mf6/test/test001h_rch_array4",
    },
    "DIMENSIONS isn't written for a list package with no rows": {
        "mf6/test/test029_lgr_parentchild",
        "mf6/test/test029_lgrsfr_parentchild",
    },
}

# cause -> models with no results to compare
NO_RESULTS: dict[str, set[str]] = {
    "MF6 rejects the original: unknown observation type CHD-FLOW": {
        "mf6/test/test106_tsnodata/alt_model",
    },
}

# models MF6 takes minutes to run
SLOW = {"mf6/test/test016_Keating", "mf6/test/test059_mvlake_lak_ss"}

TIMEOUT = 1800  # seconds, for each MF6 run


def _param(model_name):
    marks = [
        pytest.mark.xfail(reason=cause, strict=True, raises=AssertionError)
        for cause, models in RESULTS_DIFFER.items()
        if model_name in models
    ]
    marks += [
        pytest.mark.skip(reason=cause)
        for cause, models in NO_RESULTS.items()
        if model_name in models
    ]
    if model_name in SLOW:
        marks.append(pytest.mark.slow)
    return pytest.param(model_name, marks=marks)


def _mtimes(workspace: Path) -> dict[str, int]:
    return {
        path.relative_to(workspace).as_posix(): path.stat().st_mtime_ns
        for path in workspace.rglob("*")
        if path.is_file()
    }


def _run(workspace: Path) -> set[str]:
    """Run MF6 in `workspace` and return the files it wrote."""
    before = _mtimes(workspace)
    run = subprocess.run(
        ["mf6"],
        cwd=workspace,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=TIMEOUT,
    )
    assert "Normal termination" in run.stdout, run.stdout[-2000:]
    return {path for path, mtime in _mtimes(workspace).items() if before.get(path) != mtime}


def _budgets(path: Path) -> list[str]:
    """The lines of each budget table in a listing file."""
    lines, in_table = [], False
    with path.open(errors="replace") as f:
        for line in f:
            in_table = in_table or "BUDGET FOR ENTIRE MODEL" in line
            if in_table:
                lines.append(line)
                in_table = "PERCENT DISCREPANCY" not in line
    return lines


def _same(a: Path, b: Path) -> bool:
    """Whether two output files hold the same results. A listing file also
    holds run times and an echo of the input, so only its budgets count."""
    if a.suffix.lower() == ".lst":
        return _budgets(a) == _budgets(b)
    return a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize("model_name", [_param(m) for m in MODELS])
def test_results(tmp_path, model_name):
    """MF6 writes the same files, with the same results, for both."""
    original = Path(copy_to(tmp_path / "original", model_name, verbose=False))
    written = tmp_path / "written"
    # MF6 doesn't create the folders its output goes in
    for path in [original, *original.rglob("*")]:
        if path.is_dir():
            (written / path.relative_to(original)).mkdir(parents=True)
    sim = Simulation.load(original / "mfsim.nam")
    sim.workspace = written
    sim.write()

    outputs = _run(original)
    assert outputs - {"mfsim.lst"}
    assert _run(written) == outputs
    differ = sorted(p for p in outputs if not _same(original / p, written / p))
    assert not differ, f"different results in {', '.join(differ)}"
