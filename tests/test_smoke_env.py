"""Fast environment, config schema, dependency isolation, and HiGHS solver tests."""
from pathlib import Path
import re
import yaml
import pypsa


ROOT = Path(__file__).resolve().parents[1]


def test_core_imports() -> None:
    """Verify required modeling, web, and package imports succeed."""
    import de_grid  # noqa: F401
    import highspy  # noqa: F401
    import numpy  # noqa: F401
    import pandapower  # noqa: F401
    import pandas  # noqa: F401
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
