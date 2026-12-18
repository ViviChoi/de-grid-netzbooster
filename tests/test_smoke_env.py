"""Fast environment, config schema, dependency isolation, and solver/PST tests."""
from pathlib import Path
import re
import numpy as np
import pandas as pd
import pypsa
import yaml

from de_grid.smoke_check import solve_sclopf_with_pst


ROOT = Path(__file__).resolve().parents[1]


def test_core_imports() -> None:
    """Verify required modeling, web, and package imports succeed."""
    import de_grid  # noqa: F401
    import highspy  # noqa: F401
    import numpy as _np  # noqa: F401
    import pandapower  # noqa: F401
    import pandas as _pd  # noqa: F401
    import plotly  # noqa: F401
    import pyarrow  # noqa: F401
    import scipy  # noqa: F401
    import simbench  # noqa: F401
    import streamlit  # noqa: F401


def test_config_schema() -> None:
    """Verify config.yaml loads cleanly with all required structured sections."""
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    expected_top = {
        "seed",
        "simbench_code",
        "stress_week",
        "scaling",
        "costs",
        "pst",
        "netzbooster",
        "margins",
    }
    assert expected_top.issubset(cfg.keys())
    assert isinstance(cfg["seed"], int)
    assert cfg["simbench_code"] == "1-EHV-mixed--0-sw"
    assert cfg["stress_week"]["hours"] == 168
    assert cfg["pst"]["min_deg"] < 0 < cfg["pst"]["max_deg"]
    assert cfg["netzbooster"]["p_nom_mw"] == 250.0
    assert cfg["netzbooster"]["durations_h"] == [1.0, 2.0]
    assert cfg["margins"]["default_s_max_pu"] == 1.00
    assert cfg["margins"]["tight_s_max_pu"] == 0.95
    assert "redispatch_up_eur_mwh" in cfg["costs"]
    assert "wind_curtailment_eur_mwh" in cfg["costs"]


def test_requirements_isolation() -> None:
    """Verify root requirements.txt contains only lightweight web packages."""
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    pkgs = {
        re.split(r"[=<>~!]", line.strip())[0].lower()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    }
    assert pkgs == {"streamlit", "pandas", "pyarrow", "plotly", "numpy"}
    forbidden = {"simbench", "pypsa", "pandapower", "highspy", "scipy", "pytest"}
    assert not (pkgs & forbidden)


def test_highs_solver_with_pypsa() -> None:
    """Verify PyPSA + linopy + HiGHS solves a minimal 2-bus DC-OPF."""
    n = pypsa.Network()
    n.add("Bus", "b0", v_nom=380.0)
    n.add("Bus", "b1", v_nom=380.0)
    n.add("Generator", "g0", bus="b0", p_nom=200.0, marginal_cost=40.0)
    n.add("Load", "l1", bus="b1", p_set=100.0)
    n.add("Line", "line01", bus0="b0", bus1="b1", r=0.01, x=10.0, s_nom=150.0)
    status, cond = n.optimize(solver_name="highs", include_objective_constant=False)
    assert (status, cond) == ("ok", "optimal")
    assert abs(float(n.c.generators.dynamic.p.loc["now", "g0"]) - 100.0) < 1e-6


def test_pst_linopy_kvl_sclopf_and_pf_parity() -> None:
    """Verify non-zero PST angle optimization (rad->deg) matches LPF, N-1 BODF, and AC PF."""
    n = pypsa.Network()
    n.set_snapshots(["t0"])
    for b in ("B0", "B1", "B2"):
        n.add("Bus", b, v_nom=380.0)
    n.add("Generator", "G0", bus="B0", p_nom=300.0, marginal_cost=10.0, control="Slack")
    n.add("Generator", "G2", bus="B2", p_nom=300.0, marginal_cost=80.0, control="PQ")
    n.add("Load", "L2", bus="B2", p_set=150.0)
    n.add("Line", "L01", bus0="B0", bus1="B1", r=0.1, x=14.44, s_nom=100.0)
    n.add("Line", "L12", bus0="B1", bus1="B2", r=0.1, x=14.44, s_nom=100.0)
    n.add("Transformer", "PST1", bus0="B0", bus1="B2", r=0.001, x=0.1, s_nom=150.0, phase_shift=0.0)

    n_no_pst = n.copy()
    assert n_no_pst.optimize.optimize_security_constrained(
        branch_outages=["L01"],
        solver_name="highs",
        model_kwargs={"include_objective_constant": False},
    ) == ("ok", "optimal")

    n_pst = n.copy()
    res, pst_deg = solve_sclopf_with_pst(n_pst, pd.Index(["PST1"], name="name"), ["L01"], max_deg=15.0)
    assert res == ("ok", "optimal")
    assert abs(float(pst_deg.loc["PST1"])) > 0.1
    assert float(n_pst.objective) < float(n_no_pst.objective) - 100.0

    # Convert solved radian KVL angle -> degrees on Transformer.phase_shift and verify LPF/BODF/AC PF
    n_ver = n.copy()
    n_ver.c.transformers.static.loc["PST1", "phase_shift"] = float(pst_deg.loc["PST1"])
    n_ver.c.generators.static["p_set"] = n_pst.c.generators.dynamic.p.loc["t0"].values
    n_ver.lpf()
    assert np.allclose(
        n_ver.c.lines.dynamic.p0.loc["t0"].values,
        n_pst.c.lines.dynamic.p0.loc["t0"].values,
        atol=1e-9,
    )
    assert abs(
        float(n_ver.c.transformers.dynamic.p0.loc["t0", "PST1"])
        - float(n_pst.c.transformers.dynamic.p0.loc["t0", "PST1"])
    ) < 1e-9

    cont = n_ver.lpf_contingency(snapshots=["t0"], branch_outages=[("Line", "L01")])
    assert abs(float(cont[("Line", "L01")].loc[("Transformer", "PST1")]) - 150.0) < 1e-9
    assert abs(float(cont[("Line", "L01")].loc[("Line", "L12")])) < 1e-9

    pf_res = n_ver.pf(use_seed=True)
    assert bool(pf_res["converged"].all().all())
    assert abs(
        float(n_ver.c.transformers.dynamic.p0.loc["t0", "PST1"])
        - float(n_pst.c.transformers.dynamic.p0.loc["t0", "PST1"])
    ) < 0.1
