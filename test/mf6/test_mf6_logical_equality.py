"""
Logical check: flopy3 and flopy4 write input with the same meaning.

Each loads and writes a model, then flopy4 loads both rewrites and compares
them. How a file lays out its input (number format, case, constants, external
files, the order of options) doesn't count.
"""

from collections.abc import Mapping
from pathlib import PurePath

import attrs
import flopy
import numpy as np
import pytest
import xarray as xr
from modflow_devtools.models import copy_to

from flopy4.mf6.component import Component
from flopy4.mf6.simulation import Simulation

from .test_mf6_load_all_models import KNOWN_PASSING

MODELS = sorted(m for m in KNOWN_PASSING if not m.startswith("mf6/large/"))

NUMERIC = (np.ndarray, np.number, np.bool_, int, float)

# cause -> models whose rewrites differ
DIFFERS: dict[str, set[str]] = {
    "flopy3 drops blocks given in an external file (OPTIONS, DIMENSIONS, OC periods)": {
        "mf6/test/test006_2models",
        "mf6/test/test006_gwf3_disv_ext",
        "mf6/test/test024_Reilly_ext",
        "mf6/test/test051_uzfp2_openclose",
    },
    "flopy3 drops IMS's NO_PTC": {
        "mf6/test/test014_NWTP3Low_dev",
        "mf6/test/test016_Keating_disu_250",
        "mf6/test/test016_Keating_disu_250_xt3d",
        "mf6/test/test016_Keating_disu_mfusg",
        "mf6/test/test034_nwtp2",
        "mf6/test/test041_flowdivert_nwt_dev",
        "mf6/test/test053_npf-a_mfusg",
    },
    "flopy3 writes a time-array series auxiliary array as AUX, not by its name": {
        "mf6/test/test001h_evt_array4",
        "mf6/test/test001h_rch_array4",
    },
    "flopy3 doesn't copy an auxiliary array's external file": {
        "mf6/test/test027_TimeseriesTest",
        "mf6/test/test027_TimeseriesTest_idomain",
    },
    "flopy3 names a package after the comment on another's line in the name file": {
        "mf6/test/test005_advgw_tidal",
        "mf6/test/test020_NevilleTonkinTransient",
        "mf6/test/test020_NevilleTonkinTransientTS",
        "mf6/test/test020_NevilleTonkinTransientTS2",
        "mf6/test/test020_NevilleTonkinTransient_constantMAW",
        "mf6/test/test023_FlowingWell",
        "mf6/test/test024_Reilly",
    },
}


def _param(model_name):
    causes = [cause for cause, models in DIFFERS.items() if model_name in models]
    raises = (AssertionError, FileNotFoundError)
    marks = [pytest.mark.xfail(reason=c, strict=True, raises=raises) for c in causes]
    return pytest.param(model_name, marks=marks)


def _normal(value):
    """A value as plain dicts, lists, arrays and scalars, with text in lower
    case, as MF6 input is case-insensitive. Child components are left out, as
    `_normal_component` compares them by name."""
    if isinstance(value, Component):
        return None
    if isinstance(value, xr.DataArray):
        value = value.values
    if isinstance(value, (str, PurePath)):
        return str(value).lower()
    if isinstance(value, np.ndarray) and value.dtype.kind in "OUS":
        value = value.tolist()
    if attrs.has(type(value)):
        fields = {f.name: _normal(getattr(value, f.name)) for f in attrs.fields(type(value))}
        return {"type": type(value).__name__, **fields}
    if isinstance(value, Mapping):
        return {_normal(k): _normal(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)) or hasattr(value, "item_cls"):
        return [_normal(v) for v in value if not isinstance(v, Component)]
    return value


def _normal_component(component):
    """A component's input and its children's, by name."""
    normal = {"type": type(component).__name__}
    for f in attrs.fields(type(component)):
        if not f.metadata.get("block"):
            continue
        value = _normal(getattr(component, f.name))
        # the order of observation files, and of a period's output control
        # settings, has no meaning
        if f.name == "continuous" and value:
            value = sorted(value, key=lambda block: str(block["output"]))
        if normal["type"] == "Oc" and isinstance(value, dict):
            value = {k: sorted(rows or [], key=str) for k, rows in value.items()}
        normal[f.name] = value
    normal["children"] = {k.lower(): _normal_component(c) for k, c in component._children.items()}
    return normal


def _close(a, b):
    """Whether numbers are equal up to the digits flopy3 writes: 8 decimals,
    in scientific notation below 1e-3 and above 1e5."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    size = np.abs(a)
    unit = np.where((size < 1e-3) | (size > 1e5), size, np.maximum(size, 1))
    with np.errstate(invalid="ignore"):
        close = np.abs(a - b) <= 5.1e-9 * unit
    return close | (a == b) | (np.isnan(a) & np.isnan(b))


def _differences(a, b, path="sim"):
    """Describe each difference between two normal forms."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in [*a, *(k for k in b if k not in a)]:
            if k not in a or k not in b:
                yield f"{path}.{k}: only in {'flopy4' if k in a else 'flopy3'}'s"
            else:
                yield from _differences(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            yield from _differences(x, y, f"{path}[{i}]")
    elif isinstance(a, NUMERIC) and isinstance(b, NUMERIC):
        # a constant array may be 0-d on one side
        if 0 not in (np.ndim(a), np.ndim(b)) and np.shape(a) != np.shape(b):
            yield f"{path}: shape {np.shape(a)} != {np.shape(b)}"
        elif not (close := _close(a, b)).all():
            yield f"{path}: {close.size - close.sum()} of {close.size} values differ"
    elif type(a) is not type(b) or a != b:
        yield f"{path}: {a!r:.80} != {b!r:.80}"


@pytest.mark.parametrize("model_name", [_param(m) for m in MODELS])
def test_logically_equal(tmp_path, model_name):
    original = copy_to(tmp_path / "original", model_name, verbose=False)
    ours, theirs = tmp_path / "flopy4", tmp_path / "flopy3"
    ours.mkdir()

    sim = Simulation.load(original / "mfsim.nam")
    sim.workspace = ours
    sim.write()
    sim3 = flopy.mf6.MFSimulation.load(sim_ws=original, verbosity_level=0)
    sim3.set_sim_path(theirs)
    sim3.write_simulation(silent=True)

    a, b = (_normal_component(Simulation.load(ws / "mfsim.nam")) for ws in (ours, theirs))
    differences = list(_differences(a, b))
    assert not differences, "\n".join(differences[:50])
