"""Keys (MVR's packages and model names, HPC's model names, LAK's and SFR's
feature numbers) are checked when written: see `flopy4.mf6.keys`."""

import pytest

from flopy4.mf6.exg.gwfgwf import Gwfgwf
from flopy4.mf6.gwf import Dis, Drn, Gwf, Ic, Lak, Mvr, Npf, Wel
from flopy4.mf6.ims import Ims
from flopy4.mf6.keys import key_errors
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.utils.time import Time


def _gwf(name):
    gwf = Gwf(name=name, dis=Dis(nlay=1, nrow=1, ncol=2))
    Ic(parent=gwf)
    Npf(parent=gwf)
    Wel(parent=gwf, name="wel", mover=True, stress_period_data={0: [((0, 0, 0), -1.0)]})
    Drn(parent=gwf, name="drn", mover=True, stress_period_data={0: [((0, 0, 1), 1.0, 1.0)]})
    Lak(parent=gwf, name="lak", mover=True, nlakes=1, packagedata=[(0, 1.0, 1)])
    return gwf


def _mvr(packages, moves, **kwargs):
    return Mvr(
        maxpackages=len(packages),
        maxmvr=len(moves),
        packages=packages,
        stress_period_data={0: moves},
        **kwargs,
    )


def _sim(tmp_path, *models, **kwargs):
    return Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=tmp_path,
        models=list(models),
        solutiongroup=[Ims()],
        **kwargs,
    )


def test_model_mvr_keys():
    gwf = _gwf("flow")
    mvr = _mvr([("wel",), ("LAK",)], [("WEL", 0, "lak", 0, "FACTOR", 1.0)])
    mvr.parent = gwf
    assert key_errors(mvr) == []


@pytest.mark.parametrize(
    "packages, moves, error",
    [
        (
            [("wel",), ("WEL",)],
            [],
            "Mvr.packages: pname 'WEL' is listed more than once",
        ),
        (
            [("wel",), ("riv",)],
            [],
            "MVR mvr (owner flow) references unknown package riv in model flow",
        ),
        (
            [("wel",), ("drn",)],
            [("wel", 0, "riv", 0, "FACTOR", 1.0)],
            "Mvr.stress_period_data: period 0: pname2 'riv' isn't in packages",
        ),
    ],
)
def test_model_mvr_key_errors(packages, moves, error):
    gwf = _gwf("flow")
    mvr = _mvr(packages, moves)
    mvr.parent = gwf
    assert key_errors(mvr) == [error]


def test_mvr_key_error_on_write(tmp_path):
    gwf = _gwf("flow")
    _sim(tmp_path, gwf)
    _mvr([("wel",)], [("wel", 0, "drn", 0, "FACTOR", 1.0)], parent=gwf)
    with pytest.raises(ValueError, match="pname2 'drn' isn't in packages"):
        gwf.write()


def _exchange_mvr(tmp_path, packages, moves, extra=()):
    a, b = _gwf("a"), _gwf("b")
    mvr = _mvr(packages, moves, modelnames=True)
    exg = Gwfgwf(
        exgmnamea=a,
        exgmnameb=b,
        exchangedata=[((0, 0, 1), (0, 0, 0), 1, 0.5, 0.5, 1.0)],
        mvr=mvr,
    )
    _sim(tmp_path, a, b, *extra, exchanges=[exg])
    return mvr


def test_exchange_mvr_keys(tmp_path):
    """A package name is unique within its model (its scope), and a move's
    provider and receiver name a model's package."""
    mvr = _exchange_mvr(
        tmp_path,
        [("a", "wel"), ("B", "wel"), ("b", "lak")],
        [("a", "wel", 0, "b", "LAK", 0, "FACTOR", 1.0)],
    )
    assert key_errors(mvr) == []


@pytest.mark.parametrize(
    "packages, moves, error",
    [
        (
            [("a", "wel"), ("A", "WEL")],
            [],
            "Mvr.packages: pname 'WEL' (mname 'A') is listed more than once",
        ),
        (
            [("c", "wel")],
            [],
            "MVR mvr (owner gwfgwf-1) references model c outside its binding scope",
        ),
        (
            [("a", "riv")],
            [],
            "MVR mvr (owner gwfgwf-1) references unknown package riv in model a",
        ),
        (
            [("a", "wel"), ("b", "lak")],
            [("a", "wel", 0, "a", "lak", 0, "FACTOR", 1.0)],
            "Mvr.stress_period_data: period 0: pname2 'lak' (mname2 'a') isn't in packages",
        ),
    ],
)
def test_exchange_mvr_key_errors(tmp_path, packages, moves, error):
    mvr = _exchange_mvr(tmp_path, packages, moves)
    assert key_errors(mvr) == [error]


# Integer keys are 0-based indices in memory; an fk that may allow_zero is
# None (0 in the file) for no row.


def _lak(outlets=(), periods=()):
    from flopy4.mf6.gwf import Lak

    return Lak(
        nlakes=2,
        noutlets=len(outlets),
        packagedata=[(0, 1.0, 1), (1, 1.0, 1)],
        outlets=[(*o, "SPECIFIED", 0.0, 0.0, 0.0, 0.0) for o in outlets] or None,
        stress_period_data={0: list(periods)} if periods else None,
    )


def test_lak_keys():
    lak = _lak(
        outlets=[(0, 0, 1), (1, 1, None)],  # lakeout None: out of the model
        periods=[(1, "STATUS", "ACTIVE"), (1, "RATE", 1.0)],
    )
    assert key_errors(lak) == []


@pytest.mark.parametrize(
    "outlets, periods, error",
    [
        ([(0, 0, 1), (0, 1, 0)], [], "Lak.outlets: outletno 0 is listed more than once"),
        ([(0, 2, 1)], [], "Lak.outlets: lakein 2 isn't in packagedata"),
        ([(0, -1, 1)], [], "Lak.outlets: lakein -1 isn't in packagedata"),
        ([(0, 0, -1)], [], "Lak.outlets: lakeout -1 isn't in packagedata"),
        ([(0, 0, 1)], [(5, "STAGE", 1.0)], "period 0: lakeno 5 isn't in packagedata"),
        ([(0, 0, 1)], [(3, "RATE", 1.0)], "period 0: outletno 3 isn't in outlets"),
    ],
)
def test_lak_key_errors(outlets, periods, error):
    (actual,) = key_errors(_lak(outlets, periods))
    assert actual.endswith(error)


@pytest.mark.parametrize(
    "ivertcon, errors", [(None, []), (1, []), (2, ["ivertcon 2"]), (-1, ["ivertcon -1"])]
)
def test_uzf_ivertcon(ivertcon, errors):
    from flopy4.mf6.gwf import Uzf

    uzf = Uzf(
        nuzfcells=2,
        packagedata=[
            (0, (0, 0, 0), 1, ivertcon, 0.1, 1.0, 0.05, 0.3, 0.2, 3.5),
            (1, (1, 0, 0), 0, None, 0.1, 1.0, 0.05, 0.3, 0.2, 3.5),
        ],
    )
    assert [e.split(": ")[1].split(" isn't")[0] for e in key_errors(uzf)] == errors


def _sfr(ic):
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 0.001, 0.0, 1.0, 1.0, 0.03, 1, 1.0, 0)
    return Sfr(
        nreaches=2,
        packagedata=[(0, (0, 0, 0), *reach), (1, (0, 0, 1), *reach)],
        connectiondata=[(0, ic), (1, (1,))],  # reach 2's upstream is reach 1
    )


def test_sfr_ic_keys():
    # -2: reach 2 (1 in memory), downstream; the fk is on the magnitude
    assert key_errors(_sfr((-2,))) == []


def test_sfr_ic_key_errors():
    assert key_errors(_sfr((-3,))) == ["Sfr.connectiondata: ic 2 isn't in packagedata"]


def test_chf_cross_section_keys(tmp_path):
    """A CDB's cross section is a row of the model's CXS, a sibling."""
    from flopy4.mf6.chf import Chf
    from flopy4.mf6.chf.cdb import Cdb
    from flopy4.mf6.chf.cxs import Cxs

    chf = Chf(name="m")
    Cxs(parent=chf, nsections=1, npoints=2, packagedata=[(0, 2)])
    cdb = Cdb(parent=chf, stress_period_data={0: [[(0,), 0, 1.0], [(1,), 1, 1.0]]})
    assert key_errors(cdb) == ["Package cdb-1 in model m references unknown cross-section idcxs=2"]


@pytest.mark.parametrize(
    "move, error",
    [
        (
            ("wel", 1, "lak", 0),
            "MVR mvr period 1: provider id 2 is not a valid mover_provider key of flow.wel",
        ),
        (
            ("lak", 0, "lak", 0),
            "MVR mvr period 1: provider id 1 is not a valid mover_provider key of flow.lak",
        ),
        (
            ("wel", 0, "lak", 1),
            "MVR mvr period 1: receiver id 2 is not a valid mover_receiver key of flow.lak",
        ),
        (
            ("wel", 0, "wel", 0),
            "MVR mvr period 1: receiver flow.wel does not play mover_receiver role",
        ),
    ],
)
def test_model_mvr_id_errors(move, error):
    gwf = _gwf("flow")
    mvr = _mvr([("wel",), ("lak",)], [(*move, "FACTOR", 1.0)])
    mvr.parent = gwf
    assert key_errors(mvr) == [error]


def test_exchange_mvr_model_outside_exchange(tmp_path):
    """An exchange's mover names only the exchange's models."""
    mvr = _exchange_mvr(tmp_path, [("a", "wel")], [], extra=[_gwf("c")])
    mvr.packages = [("c", "wel")]
    assert key_errors(mvr) == [
        "MVR mvr (owner gwfgwf-1) references model c outside its binding scope"
    ]


@pytest.mark.parametrize(
    "period, also",
    [
        (
            [("wel", 0, "lak", 0, "FACTOR", 1.0)],
            ["MVR mvr period 1: provider flow.wel does not play mover_provider role"],
        ),
        ([], []),
    ],
)
def test_model_mvr_mover_off(period, also):
    """A mover's packages need MOVER on (rule mover_enabled), whether or not
    a period row names them."""
    gwf = _gwf("flow")
    gwf.wel[0].mover = False
    mvr = _mvr([("wel",), ("lak",)], period)
    mvr.parent = gwf
    assert key_errors(mvr) == [
        "MVR mvr (owner flow) references package wel in model flow without MOVER enabled",
        *also,
    ]


def test_model_mvr_role_off():
    """A package plays the mover roles only with MOVER on, so a period row
    naming one fails too."""
    gwf = _gwf("flow")
    gwf.lak[0].mover = False
    mvr = _mvr([("wel",), ("lak",)], [("wel", 0, "lak", 0, "FACTOR", 1.0)])
    mvr.parent = gwf
    assert key_errors(mvr) == [
        "MVR mvr (owner flow) references package lak in model flow without MOVER enabled",
        "MVR mvr period 1: receiver flow.lak does not play mover_receiver role",
    ]


def test_model_mvr_not_mover():
    """A package with no mover roles can't be listed (rule mover_enabled)."""
    from flopy4.mf6.gwf import Chd

    gwf = _gwf("flow")
    Chd(parent=gwf, name="chd", stress_period_data={0: [((0, 0, 1), 1.0)]})
    mvr = _mvr([("wel",), ("chd",)], [])
    mvr.parent = gwf
    assert key_errors(mvr) == [
        "MVR mvr (owner flow) references package chd in model flow without MOVER enabled"
    ]


def test_exchange_mvr_mover_off(tmp_path):
    a, b = _gwf("a"), _gwf("b")
    a.wel[0].mover = False
    mvr = _mvr([("a", "wel"), ("b", "wel")], [], modelnames=True)
    exg = Gwfgwf(
        exgmnamea=a,
        exgmnameb=b,
        exchangedata=[((0, 0, 1), (0, 0, 0), 1, 0.5, 0.5, 1.0)],
        mvr=mvr,
    )
    _sim(tmp_path, a, b, exchanges=[exg])
    assert key_errors(mvr) == [
        "MVR mvr (owner gwfgwf-1) references package wel in model a without MOVER enabled"
    ]


def _transport(tmp_path, pname="wel", bndno=0, exchange=True):
    from flopy4.mf6.exg.gwfgwt import Gwfgwt
    from flopy4.mf6.gwt import Dis as GwtDis
    from flopy4.mf6.gwt import Gwt, Ssm
    from flopy4.mf6.utl.spc import Spc

    gwf = _gwf("flow")
    gwt = Gwt(name="trans", dis=GwtDis(nlay=1, nrow=1, ncol=2))
    spc = Spc(maxbound=1, stress_period_data={0: [(bndno, Spc.Concentration(1.0))]})
    ssm = Ssm(parent=gwt, fileinput=[(pname, spc)])
    exchanges = [Gwfgwt(exgmnamea=gwf, exgmnameb=gwt)] if exchange else []
    _sim(tmp_path, gwf, gwt, exchanges=exchanges)
    return ssm, spc


def test_ssm_spc_keys(tmp_path):
    ssm, spc = _transport(tmp_path)
    assert spc._parent is ssm
    assert key_errors(ssm) == []
    assert key_errors(spc) == []


def test_ssm_pname_not_in_flow_model(tmp_path):
    ssm, spc = _transport(tmp_path, pname="riv")
    assert key_errors(ssm) == [
        "SSM ssm in model trans references unknown flow package riv in flow model flow"
    ]
    assert key_errors(spc) == []  # reported by SSM


def test_ssm_pname_without_exchange(tmp_path):
    """Without an exchange there's no flow model to check against."""
    ssm, spc = _transport(tmp_path, pname="riv", exchange=False)
    assert key_errors(ssm) == []
    assert key_errors(spc) == []


def test_spc_bndno_past_bounds(tmp_path):
    _, spc = _transport(tmp_path, bndno=1)
    assert key_errors(spc) == [
        "SPC trans.ssm.spc-1 period 1: bndno 2 is not a valid bound key of flow.wel"
    ]


# Connection and diversion numbers are unique within their feature
# (`pk = {scope = "ifno"}`), and referenced with it.


def _lak_connections(connections):
    from flopy4.mf6.gwf import Lak

    conn = ("VERTICAL", 0.1, 0.0, 0.0, 0.0, 0.0)
    return Lak(
        nlakes=2,
        packagedata=[(0, 1.0, 2), (1, 1.0, 1)],
        connectiondata=[
            (lake, iconn, (0, 0, i), *conn) for i, (lake, iconn) in enumerate(connections)
        ],
    )


def test_lak_connection_keys():
    # each lake numbers its own connections
    assert key_errors(_lak_connections([(0, 0), (0, 1), (1, 0)])) == []


def test_lak_connection_repeated():
    assert key_errors(_lak_connections([(0, 0), (0, 0), (1, 0)])) == [
        "Lak.connectiondata: iconn 0 (ifno 0) is listed more than once"
    ]


def test_maw_angle_names_a_connection():
    from flopy4.mf6.gwf import Maw

    maw = Maw(
        nmawwells=2,
        packagedata=[(0, 0.1, 0.0, 1.0, "THIEM", 2), (1, 0.1, 0.0, 1.0, "THIEM", 1)],
        connectiondata=[
            (0, 0, (0, 0, 0), 1.0, 0.0, 1.0, 0.2),
            (0, 1, (0, 0, 1), 1.0, 0.0, 1.0, 0.2),
            (1, 0, (0, 0, 1), 1.0, 0.0, 1.0, 0.2),
        ],
        angledata=[(0, 1, 30.0), (1, 1, 30.0)],  # well 2 has one connection
    )
    assert key_errors(maw) == ["Maw.angledata: icon 1 (ifno 1) isn't in connectiondata"]


def _sfr_diversions(periods=()):
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 0.001, 0.0, 1.0, 1.0, 0.03, 1, 1.0)
    return Sfr(
        nreaches=2,
        packagedata=[(0, (0, 0, 0), *reach, 1), (1, (0, 0, 1), *reach, 0)],
        connectiondata=[(0, (-2,)), (1, (1,))],
        diversions=[(0, 0, 1, "UPTO")],
        stress_period_data={0: [(r, Sfr.Diversion(d, 1.0)) for r, d in periods]} or None,
    )


def test_sfr_period_diversion_keys():
    assert key_errors(_sfr_diversions([(0, 0)])) == []


@pytest.mark.parametrize(
    "periods, error",
    [
        ([(0, 1)], "idv 1 (ifno 0) isn't in diversions"),
        # reach 2 has no diversions; its diversion 1 isn't reach 1's
        ([(1, 0)], "idv 0 (ifno 1) isn't in diversions"),
    ],
)
def test_sfr_period_diversion_errors(periods, error):
    assert key_errors(_sfr_diversions(periods)) == [f"Sfr.stress_period_data: period 0: {error}"]


def test_ssm_package_in_both_lists(tmp_path):
    ssm, _ = _transport(tmp_path)
    gwf = ssm._parent.flow_model
    gwf.wel[0].auxiliary = ["conc"]
    ssm.sources = [("wel", "AUX", "conc")]
    assert key_errors(ssm) == [
        "SSM ssm in model trans lists flow package wel in both SOURCES and FILEINPUT"
    ]


def test_spc_on_advanced_package(tmp_path):
    """SPC on an advanced package numbers its bounds: LAK's connections."""
    _, spc = _transport(tmp_path, pname="lak", bndno=1)
    assert key_errors(spc) == [
        "SPC trans.ssm.spc-1 period 1: bndno 2 is not a valid bound key of flow.lak"
    ]


def test_spc_on_advanced_package_with_apt(tmp_path):
    """MF6 ignores SPC on a flow package an advanced transport package is
    paired with, so it isn't checked."""
    from flopy4.mf6.gwt import Lkt

    ssm, spc = _transport(tmp_path, pname="lak", bndno=5)
    Lkt(parent=ssm._parent, name="lkt", flow_package_name="lak")
    assert key_errors(spc) == []


def test_hosted_flow_package_and_model_flow_model(tmp_path):
    """SSM hosts flow_package and mixed on Spc; Model.flow_model resolves via exchanges."""
    ssm, spc = _transport(tmp_path, pname="wel", bndno=0)
    gwt = ssm._parent
    assert spc.flow_package == "wel"
    assert spc.mixed is False
    assert gwt.flow_model is not None
    assert gwt.flow_model.name == "flow"


def test_spc_and_spca_role_checks(tmp_path):
    """SPC cannot target layer-array packages (RCHA), and SPCA can only target them."""
    from flopy4.mf6.exg.gwfgwt import Gwfgwt
    from flopy4.mf6.gwf import Rcha
    from flopy4.mf6.gwt import Dis as GwtDis
    from flopy4.mf6.gwt import Gwt, Ssm
    from flopy4.mf6.utl.spc import Spc
    from flopy4.mf6.utl.spca import Spca

    gwf = _gwf("flow")
    Rcha(parent=gwf, name="rcha", recharge={0: 0.01})
    gwt = Gwt(name="trans", dis=GwtDis(nlay=1, nrow=1, ncol=2))
    bad_spc = Spc(maxbound=1, stress_period_data={0: [(0, Spc.Concentration(1.0))]})
    bad_spca = Spca(concentration={0: 1.0})
    good_spca = Spca(concentration={0: 1.0})
    Ssm(parent=gwt, fileinput=[("rcha", bad_spc), ("wel", bad_spca)])
    _sim(tmp_path, gwf, gwt, exchanges=[Gwfgwt(exgmnamea=gwf, exgmnameb=gwt)])

    assert any("cannot target layer-array" in e for e in key_errors(bad_spc))
    assert any("can only target layer-array" in e for e in key_errors(bad_spca))

    gwt2 = Gwt(name="trans2", dis=GwtDis(nlay=1, nrow=1, ncol=2))
    Ssm(parent=gwt2, fileinput=[("rcha", good_spca)])
    _sim(tmp_path, _gwf("flow2"), gwt2)
    assert good_spca.flow_package == "rcha"


def test_obs_checks(tmp_path):
    """OBS rules catch unknown types, bad id forms, missing BOUNDNAMES, and bad names."""
    from flopy4.mf6.gwf import Rcha
    from flopy4.mf6.utl.obs import Obs

    def _obs(parent, entries):
        return Obs(
            parent=parent,
            continuous=[
                Obs.ContinuousBlock(
                    output=Obs.Output(obs_output_file_name="out.csv"),
                    continuous=entries,
                )
            ],
        )

    gwf = _gwf("flow")
    wel = gwf.wel[0]
    rcha = Rcha(parent=gwf, name="rcha", recharge={0: 0.01})

    # Valid cellid observation on WEL
    obs_ok = _obs(wel, [Obs.Continuous(obsname="o1", obstype="wel", id_=(0, 0, 0))])
    assert key_errors(obs_ok) == []

    # Unknown obstype
    obs_bad_type = _obs(wel, [Obs.Continuous(obsname="o1", obstype="CHD-FLOW", id_=(0, 0, 0))])
    assert any("unknown observation type CHD-FLOW" in e for e in key_errors(obs_bad_type))

    # Boundname without BOUNDNAMES option
    obs_no_bn = _obs(wel, [Obs.Continuous(obsname="o1", obstype="wel", id_="w1")])
    assert any("without BOUNDNAMES enabled" in e for e in key_errors(obs_no_bn))

    # Boundname enabled, unknown boundname vs known boundname
    wel.boundnames = True
    wel.stress_period_data = {0: [((0, 0, 0), -1.0, "w1")]}
    obs_unknown_bn = _obs(wel, [Obs.Continuous(obsname="o1", obstype="wel", id_="missing")])
    assert any("unknown boundname missing" in e for e in key_errors(obs_unknown_bn))
    obs_good_bn = _obs(wel, [Obs.Continuous(obsname="o1", obstype="wel", id_="W1")])
    assert key_errors(obs_good_bn) == []

    # Invalid wire form: boundname on layer-array RCHA (only cellid allowed)
    obs_bad_form = _obs(rcha, [Obs.Continuous(obsname="o1", obstype="rch", id_="r1")])
    assert any("invalid id form (boundname, none)" in e for e in key_errors(obs_bad_form))

    # Invalid wire form: unexpected id2 on WEL
    obs_extra_id2 = _obs(
        wel, [Obs.Continuous(obsname="o1", obstype="wel", id_=(0, 0, 0), id2=(0, 0, 1))]
    )
    assert any("invalid id form (cellid, cellid)" in e for e in key_errors(obs_extra_id2))

    # Unobservable target (IC has no observations)
    obs_unobs = _obs(gwf.ic, [Obs.Continuous(obsname="o1", obstype="head", id_=(0, 0, 0))])
    assert any("does not support observations" in e for e in key_errors(obs_unobs))


def test_evaluate_rules_simulation(tmp_path):
    """Checking a whole simulation reports option conflicts and SFR cycles."""
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.rules import evaluate_rules

    gwf = Gwf(
        name="flow",
        newtonoptions=True,
        dis=Dis(nlay=1, nrow=1, ncol=2, top=1.0, botm=2.0),
    )
    Npf(parent=gwf, perched=True)
    Wel(parent=gwf, name="w1", auxmultname="missing_aux", stress_period_data={0: [((0, 0, 0), -1)]})
    reach = (1.0, 1.0, 0.001, 0.0, 1.0, 1.0, 0.03, 2, 1.0, 0)
    Sfr(
        parent=gwf,
        name="sfr",
        nreaches=2,
        packagedata=[(0, (0, 0, 0), *reach), (1, (0, 0, 1), *reach)],
        connectiondata=[(0, (2, -2)), (1, (1, -1))],  # 1 -> 2 -> 1 cycle
    )
    sim = _sim(tmp_path, gwf)

    violations = evaluate_rules(sim)
    preds = {v.rule for v in violations}
    assert "npf_newton_perched" in preds
    assert "auxmultname_missing_aux" in preds
    assert "sfr_cycle" in preds


def test_evaluate_rules_rcha_on_disu(tmp_path):
    """Layer-array recharge is reported on a DISU grid."""
    from flopy4.mf6.gwf import Disu, Rcha
    from flopy4.mf6.rules import evaluate_rules

    gwf = Gwf(
        name="flow",
        dis=Disu(
            nodes=1,
            nja=1,
            top=1.0,
            bot=0.0,
            area=1.0,
            iac=[1],
            ja=[0],
            ihc=[1],
            cl12=[0.0],
            hwva=[0.0],
        ),
    )
    Rcha(parent=gwf)
    assert "array_input_disu" in {v.rule for v in evaluate_rules(_sim(tmp_path, gwf))}


def test_sfr_ats_courant_requires_storage():
    """SFR with ATS_COURANT and without STORAGE is reported."""
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.rules import evaluate_rules

    gwf = Gwf(name="flow", dis=Dis(nlay=1, nrow=1, ncol=2))
    reach = (1.0, 1.0, 0.001, 0.0, 1.0, 1.0, 0.03, 0, 1.0, 0)
    sfr = Sfr(
        parent=gwf, name="sfr", nreaches=1, ats_courant=0.5, packagedata=[(0, (0, 0, 0), *reach)]
    )
    assert "sfr_ats_courant_no_storage" in {v.rule for v in evaluate_rules(gwf)}
    sfr.storage = True
    assert "sfr_ats_courant_no_storage" not in {v.rule for v in evaluate_rules(gwf)}
