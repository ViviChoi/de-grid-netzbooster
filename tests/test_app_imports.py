"""AST dependency isolation, benchmark parity, and Streamlit AppTest checks for all 5 pages."""
from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest
from streamlit.testing.v1 import AppTest
import yaml

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
PAGES_DIR = APP_DIR / "pages"
BENCHMARKS_YAML = ROOT / "config" / "benchmarks_de_grid.yaml"

FORBIDDEN_TOP_LEVEL_MODULES = {
    "pypsa",
    "pandapower",
    "simbench",
    "highspy",
    "scipy",
    "yaml",
    "dotenv",
    "python_dotenv",
    "de_grid",
    "pytest",
}

ALLOWED_THIRD_PARTY_MODULES = {
    "streamlit",
    "pandas",
    "pyarrow",
    "plotly",
    "numpy",
    "utils",
}

ALL_APP_PAGES = [
    APP_DIR / "Home.py",
    PAGES_DIR / "1_N1_Topology_Simulator.py",
    PAGES_DIR / "2_168h_Stress_Week.py",
    PAGES_DIR / "3_Siting_and_AC_Audit.py",
    PAGES_DIR / "4_Operator_Notes.py",
]


def _extract_top_level_imports(py_path: Path) -> set[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def test_streamlit_config_toml_theme() -> None:
    """Verify .streamlit/config.toml enforces the clean light TSO cockpit theme."""
    cfg_path = ROOT / ".streamlit" / "config.toml"
    assert cfg_path.exists()
    txt = cfg_path.read_text(encoding="utf-8")
    assert 'primaryColor = "#0F4C81"' in txt
    assert 'backgroundColor = "#FFFFFF"' in txt
    assert 'secondaryBackgroundColor = "#F6F8FA"' in txt
    assert 'textColor = "#1F2937"' in txt
    assert 'font = "sans serif"' in txt


def test_app_ast_zero_forbidden_imports() -> None:
    """Verify no file in app/ imports heavy grid solvers, yaml, dotenv, or de_grid."""
    py_files = sorted(APP_DIR.rglob("*.py"))
    assert len(py_files) == 6  # utils.py + Home.py + 4 pages

    stdlib_names = getattr(sys, "stdlib_module_names", set())
    for py_path in py_files:
        mods = _extract_top_level_imports(py_path)
        bad = mods & FORBIDDEN_TOP_LEVEL_MODULES
        assert not bad, f"{py_path.relative_to(ROOT)} imports forbidden modules: {bad}"

        non_stdlib = mods - stdlib_names
        unexpected = non_stdlib - ALLOWED_THIRD_PARTY_MODULES
        assert not unexpected, (
            f"{py_path.relative_to(ROOT)} imports modules absent from requirements.txt: {unexpected}"
        )


def test_utils_data_loaders_and_benchmark_parity() -> None:
    """Verify all data loaders return non-empty, zero-NaN data and match benchmarks YAML."""
    if str(APP_DIR) not in sys.path:
        sys.path.insert(0, str(APP_DIR))
    import utils

    kpis = utils.load_kpis()
    assert "kpis" in kpis and "h4_audit" in kpis

    for loader in (
        utils.load_hypotheses,
        utils.load_topology_buses,
        utils.load_topology_lines,
        utils.load_stress_week_inputs,
        utils.load_mode_a_summary,
        utils.load_mode_a_lines,
        utils.load_mode_a_buses,
        utils.load_mode_b_dispatch,
        utils.load_siting_comparison,
        utils.load_dc_vs_ac_audit,
        utils.load_dc_vs_ac_buses,
    ):
        df = loader()
        assert len(df) > 0, f"{loader.__name__} returned empty DataFrame"
        assert not bool(df.isna().any().any()), f"{loader.__name__} contains NaNs"

    yaml_ctx = yaml.safe_load(BENCHMARKS_YAML.read_text(encoding="utf-8"))
    app_scale = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in utils.DE_BENCHMARK_CONTEXT["german_redispatch_context"]["annual_national_scale"].items()
    }
    yaml_scale = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in yaml_ctx["german_redispatch_context"]["annual_national_scale"].items()
    }
    assert app_scale == yaml_scale
    app_pilot = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in utils.DE_BENCHMARK_CONTEXT["netzbooster_context"]["reference_pilot"].items()
    }
    yaml_pilot = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in yaml_ctx["netzbooster_context"]["reference_pilot"].items()
    }
    assert app_pilot == yaml_pilot
    assert utils.DE_BENCHMARK_CONTEXT["benchmark_scale_caveats"] == yaml_ctx["benchmark_scale_caveats"]


@pytest.mark.parametrize("page_path", ALL_APP_PAGES, ids=[p.name for p in ALL_APP_PAGES])
def test_all_pages_render_cleanly_with_apptest(page_path: Path) -> None:
    """Execute each Streamlit page via AppTest and verify zero exceptions, zero NaNs, and rendered metrics."""
    at = AppTest.from_file(str(page_path), default_timeout=20)
    at.run()

    assert not at.exception, f"Exception on {page_path.name}: {at.exception}"
    assert not at.error, f"Error widget on {page_path.name}: {at.error}"
    assert len(at.metric) >= 3, f"Expected >=3 KPI metrics on {page_path.name}"

    for m in at.metric:
        assert "nan" not in str(m.value).lower(), f"NaN in metric value on {page_path.name}: {m}"
        assert "nan" not in str(m.delta).lower(), f"NaN in metric delta on {page_path.name}: {m}"

    # Every page renders the shared honesty banner and footer
    md_text = "\n".join(str(el.value) for el in at.markdown)
    assert "Stylized Open German EHV Benchmark (SimBench 1-EHV-mixed)" in md_text
    assert "Fraunhofer IEE" in md_text
    assert "MIT License" in md_text


def test_n1_simulator_interactions_update_metrics() -> None:
    """Verify Page 2 outage selectbox & scenario radio switch cleanly update live KPIs."""
    page_path = PAGES_DIR / "1_N1_Topology_Simulator.py"
    at = AppTest.from_file(str(page_path), default_timeout=20)
    at.run()
    assert not at.exception

    # Default: EHV Line 825 + Copper-Plate -> 809.99% max loading
    assert at.metric[0].value == "809.99%"
    assert at.metric[2].value == "€0"

    # Switch scenario to +Netzbooster
    at.radio[0].set_value("+Netzbooster").run()
    assert not at.exception
    assert at.metric[0].value == "126.88%"
    assert at.metric[2].value == "€684,613"

    # Switch outage to Normal (N-0) + Redispatch 2.0
    at.selectbox[0].set_value("Normal (N-0)").run()
    at.radio[0].set_value("Redispatch 2.0").run()
    assert not at.exception
    assert at.metric[0].value == "123.39%"


def test_siting_and_ac_audit_interactions() -> None:
    """Verify Page 4 scenario and thermal margin radio toggles execute cleanly."""
    page_path = PAGES_DIR / "3_Siting_and_AC_Audit.py"
    at = AppTest.from_file(str(page_path), default_timeout=20)
    at.run()
    assert not at.exception

    at.radio[0].set_value("+PST").run()
    at.radio[1].set_value(0.95).run()
    assert not at.exception
    for m in at.metric:
        assert "nan" not in str(m.value).lower()
