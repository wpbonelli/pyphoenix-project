"""Tests for Layer 1 concept-lens conversions, xarray option-label separation, and Tier E diff."""

import numpy as np
import pytest

from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs
from flopy4.mf6._types import TimeArraySeriesRef, TimeSeriesRef
from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.convert import (
    LensConditionError,
    concept_conditions,
    list_to_grid,
    rch_to_rcha,
    rcha_to_rch,
    rcha_to_rch_report,
    wel_to_welg,
    welg_to_wel,
)
from flopy4.mf6.equivalence import logical_diff
from flopy4.mf6.gwf import Chd, Dis, Disu, Gwf, Ic, Npf, Oc, Rch, Rcha, Sto, Wel, Welg
from flopy4.mf6.ims import Ims
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.utils.time import Time

SHAPE = (2, 3, 4)


def _gwf(idomain=None, nper=3):
    nlay, nrow, ncol = SHAPE
    dis = Dis(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=10.0,
        delc=10.0,
        top=10.0,
        botm=[5.0, 0.0],
        idomain=np.ones(SHAPE, dtype=int) if idomain is None else idomain,
    )
    return Gwf(name="gwf", dis=dis, dims={"nper": nper})


def test_concept_conditions_loaded_from_layer1():
    """Partiality conditions come directly from modflow_devtools.spec.logical concepts."""
    rch_conds = concept_conditions("recharge", "gwf-rcha")
    assert any("boundnames" in c for c in rch_conds)
    assert any("DISU" in c for c in rch_conds)
    wel_conds = concept_conditions("wel", "gwf-welg")
    assert any("at most one entry" in c for c in wel_conds)


def test_rcha_rch_roundtrip_and_advisory():
    """Rcha -> Rch -> Rcha preserves recharge, irch, aux, and reports FIXED_CELL partiality."""
    idomain = np.ones(SHAPE, dtype=int)
    idomain[0, 0, 0] = 0
    gwf = _gwf(idomain=idomain)

    ncpl = SHAPE[1] * SHAPE[2]
    r0 = np.linspace(0.001, 0.012, ncpl)
    r2 = np.full(ncpl, 0.005)
    irch0 = np.zeros(ncpl, dtype=int)
    irch0[3] = 1
    aux0 = np.full(ncpl, 2.5)

    rcha = Rcha(
        parent=gwf,
        auxiliary=["mult"],
        auxmultname="mult",
        save_flows=True,
        recharge={0: r0, 2: r2},
        irch={0: irch0},
        aux={0: {"mult": aux0}},
    )
    report = rcha_to_rch_report(rcha)
    assert any("FIXED_CELL" in note for note in report.notes)
    rch = report.package
    assert isinstance(rch, Rch)
    assert rch.save_flows is True
    assert rch.auxmultname == "mult"
    assert sorted(rch.stress_period_data) == [0, 2]

    # Attach converted RCH to a model and round-trip back to RCHA
    gwf2 = _gwf()
    rch.parent = gwf2
    rcha2 = rch_to_rcha(rch)
    assert isinstance(rcha2, Rcha)
    np.testing.assert_allclose(rcha2.recharge[0], r0)
    np.testing.assert_allclose(rcha2.recharge[2], r2)
    np.testing.assert_array_equal(rcha2.irch[0], irch0)
    np.testing.assert_allclose(rcha2.aux[0]["mult"], aux0)


def test_rch_to_rcha_partial_conditions():
    """RCH -> RCHA raises LensConditionError when Layer 1 partiality conditions fail."""
    gwf = _gwf()

    # Duplicate (row, col) column in same period
    rch_dup = Rch(
        parent=gwf,
        stress_period_data={0: [((0, 0, 0), 0.01), ((1, 0, 0), 0.02)]},
    )
    with pytest.raises(LensConditionError, match="at most one recharge entry"):
        rch_to_rcha(rch_dup)

    # Boundnames active
    rch_bn = Rch(
        parent=_gwf(),
        boundnames=True,
        stress_period_data={0: [((0, 0, 0), 0.01, "zone1")]},
    )
    with pytest.raises(LensConditionError, match="boundnames"):
        rch_to_rcha(rch_bn)

    # Time series reference
    rch_ts = Rch(
        parent=_gwf(),
        stress_period_data={0: [((0, 0, 0), TimeSeriesRef("ts1"))]},
    )
    with pytest.raises(LensConditionError, match="time-series"):
        rch_to_rcha(rch_ts)

    # DISU grid (not layered)
    gwf_disu = Gwf(name="u", dis=Disu(nodes=4, nja=4))
    rch_disu = Rch(parent=gwf_disu, stress_period_data={0: [((0,), 0.01)]})
    with pytest.raises(LensConditionError, match="DISU"):
        rch_to_rcha(rch_disu)


def test_rcha_to_rch_rejects_tas():
    """RCHA -> RCH raises LensConditionError when period data uses a time-array series."""
    gwf = _gwf()
    rcha = Rcha(parent=gwf, recharge={0: TimeArraySeriesRef("tas_rch")})
    with pytest.raises(LensConditionError, match="time-array series"):
        rcha_to_rch(rcha)


def test_rcha_rch_mf6_head_parity(function_tmpdir):
    """MF6 produces identical heads for RCHA, converted RCH, and round-tripped RCHA."""
    ncpl = SHAPE[1] * SHAPE[2]
    r0 = np.linspace(0.001, 0.005, ncpl)
    r2 = np.linspace(0.002, 0.006, ncpl)
    irch0 = np.zeros(ncpl, dtype=int)
    irch0[2] = 1

    def run(ws, mode: str) -> bytes:
        ims = Ims(models=["gwf"], linear_acceleration="bicgstab")
        tdis = Time(perlen=[1.0] * 3, nstp=[1] * 3)
        sim = Simulation(name="sim", workspace=ws, tdis=tdis, solutiongroup=[ims])
        nlay, nrow, ncol = SHAPE
        dis = Dis(
            nlay=nlay,
            nrow=nrow,
            ncol=ncol,
            delr=10.0,
            delc=10.0,
            top=10.0,
            botm=[5.0, 0.0],
        )
        gwf = Gwf(parent=sim, name="gwf", dis=dis)
        Ic(parent=gwf, strt=8.0)
        Npf(parent=gwf, icelltype=0, k=1.0)
        Chd(parent=gwf, stress_period_data={0: [((0, 0, 0), 8.0)]})
        rcha = Rcha(parent=gwf, fixed_cell=True, recharge={0: r0, 2: r2}, irch={0: irch0})
        if mode == "rch":
            gwf.rch = [rcha_to_rch(rcha)]
        elif mode == "roundtrip":
            rch = rcha_to_rch(rcha)
            gwf.rch = [rch]
            gwf.rch = [rch_to_rcha(rch)]
        Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
        sim.write()
        sim.run()
        return (ws / "gwf.hds").read_bytes()

    h_rcha = run(function_tmpdir / "rcha", "rcha")
    h_rch = run(function_tmpdir / "rch", "rch")
    h_rt = run(function_tmpdir / "rt", "roundtrip")
    assert h_rcha == h_rch == h_rt


def test_wel_welg_roundtrip_and_partial_conditions(function_tmpdir):
    """Wel -> Welg -> Wel preserves values, checks partial conditions, and matches MF6 heads."""
    gwf = _gwf()
    wel_dup = Wel(
        parent=gwf,
        stress_period_data={0: [((0, 1, 1), -1.0), ((0, 1, 1), -2.0)]},
    )
    with pytest.raises(LensConditionError, match="at most one entry"):
        wel_to_welg(wel_dup)

    wel_bn = Wel(
        parent=_gwf(),
        boundnames=True,
        stress_period_data={0: [((0, 1, 1), -1.0, "w1")]},
    )
    with pytest.raises(LensConditionError, match="boundnames"):
        wel_to_welg(wel_bn)

    wel_ts = Wel(
        parent=_gwf(),
        stress_period_data={0: [((0, 1, 1), TimeSeriesRef("q_ts"))]},
    )
    with pytest.raises(LensConditionError, match="time-series"):
        list_to_grid(wel_ts)

    def run(ws, mode: str) -> bytes:
        ims = Ims(models=["gwf"], linear_acceleration="bicgstab")
        tdis = Time(perlen=[1.0] * 3, nstp=[1] * 3)
        sim = Simulation(name="sim", workspace=ws, tdis=tdis, solutiongroup=[ims])
        nlay, nrow, ncol = SHAPE
        dis = Dis(
            nlay=nlay,
            nrow=nrow,
            ncol=ncol,
            delr=10.0,
            delc=10.0,
            top=10.0,
            botm=[5.0, 0.0],
        )
        gwf = Gwf(parent=sim, name="gwf", dis=dis)
        Ic(parent=gwf, strt=8.0)
        Npf(parent=gwf, icelltype=0, k=1.0)
        Chd(parent=gwf, stress_period_data={0: [((0, 0, 0), 8.0)]})
        wel = Wel(
            parent=gwf,
            stress_period_data={
                0: [((0, 1, 2), -1.5), ((1, 2, 3), -2.5)],
                1: [],
                2: [((0, 2, 1), -3.0)],
            },
        )
        if mode == "welg":
            welg = wel_to_welg(wel)
            assert isinstance(welg, Welg)
            assert welg.q[1] is None
            assert np.sum(welg.q[0] != FILL_DNODATA) == 2
            gwf.wel = [welg]
        elif mode == "roundtrip":
            welg = wel_to_welg(wel)
            gwf.wel = [welg]
            gwf.wel = [welg_to_wel(welg)]
        Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
        sim.write()
        sim.run()
        return (ws / "gwf.hds").read_bytes()

    h_wel = run(function_tmpdir / "wel", "wel")
    h_welg = run(function_tmpdir / "welg", "welg")
    h_rt = run(function_tmpdir / "rt", "roundtrip")
    assert h_wel == h_welg == h_rt


def test_xarray_option_label_separation():
    """Package.to_xarray() and attrs_to_dataset(separate_encoding=True) separate option labels."""
    gwf = _gwf()
    sto = Sto(
        parent=gwf,
        iconvert=1,
        ss=1e-5,
        sy=0.2,
        storagecoefficient=True,  # layout
        save_flows=True,  # directive
        ss_confined_only=True,  # logical
    )
    ds = sto.to_xarray()
    assert ds.attrs.get("ss_confined_only") is True
    assert "storagecoefficient" not in ds.attrs
    assert "save_flows" not in ds.attrs
    assert ds.encoding["layout"]["storagecoefficient"] is True
    assert ds.encoding["directive"]["save_flows"] is True

    # Generic attrs_to_dataset(separate_encoding=True) round-trips via dataset_to_attrs
    ds_sep = attrs_to_dataset(sto, separate_encoding=True)
    assert ds_sep.encoding["layout"]["storagecoefficient"] is True
    assert ds_sep.encoding["directive"]["save_flows"] is True
    assert "storagecoefficient" not in ds_sep.attrs
    rebuilt = dataset_to_attrs(Sto, ds_sep)
    assert rebuilt.storagecoefficient is True
    assert rebuilt.save_flows is True
    assert rebuilt.ss_confined_only is True

    # Variant constant (readasarrays) lands in ds.encoding["layout"]
    rcha = Rcha(parent=gwf, fixed_cell=True, print_input=True, recharge={0: 0.01})
    rds = rcha.to_xarray()
    assert rds.attrs["fixed_cell"] is True
    assert rds.encoding["layout"]["readasarrays"] is True
    assert rds.encoding["directive"]["print_input"] is True

    # List package to_xarray() / from_xarray() preserves logical & directive options
    wel = Wel(
        parent=gwf,
        mover=True,
        save_flows=True,
        stress_period_data={0: [((0, 0, 1), -1.0)]},
    )
    wds = wel.to_xarray()
    assert wds.attrs["mover"] is True
    assert wds.encoding["directive"]["save_flows"] is True
    wel2 = Wel(parent=_gwf())
    wel2.from_xarray(wds)
    assert wel2.mover is True
    assert wel2.save_flows is True


def test_tier_e_logical_diff():
    """logical_diff ignores directive/layout options and filenames, catches logical changes."""
    gwf_a = _gwf()
    Npf(parent=gwf_a, k=1.0, save_flows=True, save_specific_discharge=True, filename="a.npf")
    Wel(
        parent=gwf_a,
        name="wel",
        mover=True,
        print_flows=True,
        stress_period_data={0: [((0, 0, 1), -1.0)]},
    )

    gwf_b = _gwf()
    Npf(
        parent=gwf_b,
        k=np.ones(SHAPE, dtype=float).ravel(),
        save_flows=False,
        save_specific_discharge=False,
        filename="b.npf",
    )
    Wel(
        parent=gwf_b,
        name="WEL",
        mover=True,
        print_flows=False,
        stress_period_data={0: [((0, 0, 1), -1.0)]},
    )

    assert logical_diff(gwf_a, gwf_b) == []

    # Changing a logical option IS reported
    gwf_b.wel[0].mover = False
    diffs = logical_diff(gwf_a, gwf_b)
    assert any("mover" in d for d in diffs)
