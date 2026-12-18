"""Fast schema, integrity, size, and H1-H4 verification tests for Stage 4 processed artifacts."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import yaml

from de_grid.pipeline import _build_h4_audit_tables, _write_kpis_with_exact_sizes


ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
BENCHMARKS_YAML = ROOT / "config" / "benchmarks_de_grid.yaml"

REQUIRED_PARQUETS = (
    "topology_buses.parquet",
    "topology_lines.parquet",
    "stress_week_inputs.parquet",
    "mode_a_peak_n1_lines.parquet",
    "mode_a_peak_n1_buses.parquet",
    "mode_a_summary.parquet",
    "mode_b_hourly_dispatch.parquet",
    "siting_comparison.parquet",
    "dc_vs_ac_audit.parquet",
    "dc_vs_ac_buses.parquet",
    "hypotheses_verdicts.parquet",
)


def test_benchmarks_yaml_honesty_and_schema() -> None:
    """Verify public German benchmark context YAML exists with explicit scale caveats."""
    assert BENCHMARKS_YAML.exists()
    data = yaml.safe_load(BENCHMARKS_YAML.read_text(encoding="utf-8"))
    for section in (
        "metadata",
        "german_redispatch_context",
        "netzbooster_context",
        "benchmark_scale_caveats",
    ):
        assert section in data

    nb_pilot = data["netzbooster_context"]["reference_pilot"]
    assert nb_pilot["rated_power_mw"] == 250.0
    assert nb_pilot["energy_capacity_mwh"] == 250.0
    assert "Kupferzell" in nb_pilot["name"]
    assert data["netzbooster_context"]["commercial_arbitrage_allowed"] is False
    assert len(data["benchmark_scale_caveats"]) >= 3


def test_processed_artifacts_exist_zero_nans_and_under_10mb() -> None:
    """Verify all processed parquets & JSON exist, have zero NaNs, and stay strictly < 10 MB."""
    for fname in REQUIRED_PARQUETS:
        path = PROCESSED_DIR / fname
        assert path.exists(), f"Missing processed parquet: {path}"
        df = pd.read_parquet(path)
        assert len(df) > 0, f"Empty dataframe in {fname}"
        assert not bool(df.isna().any().any()), f"NaNs found in {fname}: {df.columns[df.isna().any()].tolist()}"

    kpis_path = PROCESSED_DIR / "kpis_summary.json"
    assert kpis_path.exists()
    kpis = json.loads(kpis_path.read_text(encoding="utf-8"))
    assert "kpis" in kpis
    assert "hypotheses" in kpis
    assert "top5_n1_contingencies" in kpis
    assert "h4_audit" in kpis

    actual_sizes = {
        p.name: p.stat().st_size
        for p in PROCESSED_DIR.iterdir()
        if p.is_file() and p.suffix in {".parquet", ".json"}
    }
    total_bytes = sum(actual_sizes.values())
    assert total_bytes < 10 * 1024 * 1024, f"data/processed/ exceeds 10 MB: {total_bytes} bytes"
    assert kpis["artifact_sizes_bytes"]["kpis_summary.json"] == actual_sizes["kpis_summary.json"]
    assert kpis["artifact_sizes_bytes"]["total_bytes"] == total_bytes
    for fname, sz in actual_sizes.items():
        assert kpis["artifact_sizes_bytes"][fname] == sz


def test_mode_a_peak_n1_contracts_and_physics() -> None:
    """Verify Mode A line, bus, and summary schemas across 11 outages x 4 scenarios."""
    lines_df = pd.read_parquet(PROCESSED_DIR / "mode_a_peak_n1_lines.parquet")
    buses_df = pd.read_parquet(PROCESSED_DIR / "mode_a_peak_n1_buses.parquet")
    sum_df = pd.read_parquet(PROCESSED_DIR / "mode_a_summary.parquet")

    expected_scenarios = {"Copper-Plate", "Redispatch 2.0", "+PST", "+Netzbooster"}
    assert set(sum_df["scenario"].unique()) == expected_scenarios
    assert len(sum_df) == 44
    assert "Normal (N-0)" in set(sum_df["outage_id"].unique())
    assert sum_df["outage_id"].nunique() == 11
    assert bool(sum_df["ac_converged"].all())

    req_line_cols = {
        "outage_id",
        "scenario",
        "line_name",
        "bus0",
        "bus1",
        "s_nom_mva",
        "p0_mw",
        "s_mva",
        "loading_pct",
        "is_outaged",
        "is_overloaded",
    }
    assert req_line_cols.issubset(lines_df.columns)
    assert len(lines_df) == 44 * 849

    out_rows = lines_df[lines_df["is_outaged"]]
    assert len(out_rows) == 10 * 4
    assert (out_rows["s_mva"] == 0.0).all()
    assert (out_rows["loading_pct"] == 0.0).all()
    assert (~out_rows["is_overloaded"]).all()

    req_bus_cols = {"outage_id", "scenario", "bus_name", "v_mag_pu", "v_violation"}
    assert req_bus_cols.issubset(buses_df.columns)
    assert len(buses_df) == 44 * 571
    assert buses_df["v_mag_pu"].between(0.85, 1.25).all()

    # Physical check: Copper-Plate worst N-1 >> Redispatch scenarios
    cp_n0 = sum_df[(sum_df["outage_id"] == "Normal (N-0)") & (sum_df["scenario"] == "Copper-Plate")].iloc[0]
    cp_n1_max = sum_df[(sum_df["outage_id"] != "Normal (N-0)") & (sum_df["scenario"] == "Copper-Plate")]["max_loading_pct"].max()
    assert float(cp_n0["max_loading_pct"]) > 300.0
    assert float(cp_n1_max) > 700.0


def test_mode_b_hourly_and_siting_matrix_invariants() -> None:
    """Verify 168h Mode B ledger and 8-variant siting comparison monotonicity & SOC bounds."""
    mb = pd.read_parquet(PROCESSED_DIR / "mode_b_hourly_dispatch.parquet")
    siting = pd.read_parquet(PROCESSED_DIR / "siting_comparison.parquet")

    expected_scenarios = {
        "Copper-Plate",
        "Redispatch 2.0",
        "+PST",
        "+Netzbooster (1h)",
        "+Netzbooster (2h)",
    }
    assert set(mb["scenario"].unique()) == expected_scenarios
    assert len(mb) == 5 * 168

    req_mb_cols = {
        "hour_idx",
        "timestamp",
        "scenario",
        "total_load_mw",
        "available_wind_mw",
        "curtailed_wind_mw",
        "thermal_up_mw",
        "thermal_down_mw",
        "redispatch_cost_eur",
        "bess_charge_mw",
        "bess_discharge_mw",
        "bess_soc_pu",
        "bess_soc_mwh",
        "bess_loss_cost_eur",
        "max_dc_loading_pct",
        "max_ac_loading_pct",
    }
    assert req_mb_cols.issubset(mb.columns)
    assert (mb["bess_soc_pu"] >= -1e-6).all()
    assert (mb["bess_soc_pu"] <= 1.0 + 1e-6).all()
    assert (mb["bess_loss_cost_eur"] >= -1e-6).all()

    totals = mb.groupby("scenario")["redispatch_cost_eur"].sum()
    assert float(totals["+PST"]) < float(totals["Redispatch 2.0"])
    assert float(totals["+Netzbooster (1h)"]) <= float(totals["+PST"])
    assert float(totals["+Netzbooster (2h)"]) <= float(totals["+Netzbooster (1h)"])

    assert len(siting) == 8
    assert set(siting["site_id"].unique()) == {"sending_wind", "receiving_load", "dual_end", "non_critical"}
    assert set(siting["duration_h"].unique()) == {1.0, 2.0}
    assert (siting["simultaneous_hours"] == 0).all()
    assert (siting["savings_vs_b_eur"] >= -1e-2).all()
    assert int(siting["is_best_for_duration"].sum()) == 2
    assert int(siting["is_overall_winner"].sum()) == 1
    ctrl_rows = siting[siting["site_id"] == "non_critical"]
    assert (ctrl_rows["savings_vs_b_eur"].abs() < 1e-2).all()


def test_dc_vs_ac_audit_and_hypotheses_verdicts() -> None:
    """Verify DC-vs-AC audit data, H1-H4 verdicts, and kpis_summary.json consistency."""
    audit = pd.read_parquet(PROCESSED_DIR / "dc_vs_ac_audit.parquet")
    buses = pd.read_parquet(PROCESSED_DIR / "dc_vs_ac_buses.parquet")
    verdicts = pd.read_parquet(PROCESSED_DIR / "hypotheses_verdicts.parquet")
    kpis = json.loads((PROCESSED_DIR / "kpis_summary.json").read_text(encoding="utf-8"))

    assert set(audit["scenario"].unique()) == {"+PST", "+Netzbooster"}
    assert audit["s_max_pu"].dtype == np.float64
    assert (audit["s_max_pu"] == 0.95).sum() > 0
    assert (audit["s_max_pu"] == 1.0).sum() > 0
    assert {round(float(x), 2) for x in audit["s_max_pu"].unique()} == {0.95, 1.00}
    assert bool(audit["is_peak_wind_hour"].any())

    # DC SCLOPF loading strictly respects respective thermal limit
    dc_100 = audit[audit["s_max_pu"] == 1.0]["dc_loading_pct"].max()
    dc_095 = audit[audit["s_max_pu"] == 0.95]["dc_loading_pct"].max()
    assert float(dc_100) <= 100.0 + 1e-2
    assert float(dc_095) <= 95.0 + 1e-2

    assert len(buses) == 4 * 571
    assert set(verdicts["hypothesis_id"]) == {"H1", "H2", "H3", "H4"}
    assert set(verdicts["verdict"]).issubset({"PASS", "FAIL", "MIXED"})
    assert len(kpis["top5_n1_contingencies"]) == 5

    h4 = kpis["h4_audit"]
    assert h4["netzbooster_095"]["ac_overloaded_line_instances"] < h4["netzbooster_100"]["ac_overloaded_line_instances"]
    assert h4["netzbooster_095"]["max_ac_line_loading_pct"] < h4["netzbooster_100"]["max_ac_line_loading_pct"]


def test_pipeline_helpers_float64_and_exact_kpis_sizes(tmp_path: Path) -> None:
    """Directly verify fixed pipeline helpers: float64 s_max_pu and fixed-point kpis_summary.json sizes."""
    dummy_pq = tmp_path / "dummy.parquet"
    pd.DataFrame({"x": [1, 2, 3]}).to_parquet(dummy_pq, index=False)

    kpis_p = tmp_path / "kpis_summary.json"
    payload = {"kpis": {"example": 1.0}}
    sizes, total = _write_kpis_with_exact_sizes(kpis_p, tmp_path, payload)

    written = json.loads(kpis_p.read_text(encoding="utf-8"))
    assert sizes["kpis_summary.json"] == kpis_p.stat().st_size
    assert written["artifact_sizes_bytes"]["kpis_summary.json"] == kpis_p.stat().st_size
    assert written["artifact_sizes_bytes"]["dummy.parquet"] == dummy_pq.stat().st_size
    assert written["artifact_sizes_bytes"]["total_bytes"] == total
    assert total == dummy_pq.stat().st_size + kpis_p.stat().st_size

    mock_grid = SimpleNamespace(
        lines=pd.DataFrame(
            {"bus0": ["B0"], "bus1": ["B1"], "corridor_type": ["North-South"], "s_nom": [500.0]},
            index=pd.Index(["L0"]),
        ),
        buses=pd.DataFrame(
            {"v_nom": [380.0, 380.0], "region": ["North", "South"]},
            index=pd.Index(["B0", "B1"]),
        ),
    )
    mock_sw = SimpleNamespace(peak_hour_idx=0)
    mock_cfg = SimpleNamespace(margins=SimpleNamespace(v_min_pu=0.95, v_max_pu=1.05))
    idx_h = pd.Index([0], name="snapshot")
    ac_100 = SimpleNamespace(
        dc_line_loading_pct=pd.DataFrame({"L0": [99.0]}, index=idx_h),
        ac_line_loading_pct=pd.DataFrame({"L0": [104.0]}, index=idx_h),
        bus_vm_pu=pd.DataFrame({"B0": [1.01], "B1": [0.99]}, index=idx_h),
    )
    ac_095 = SimpleNamespace(
        dc_line_loading_pct=pd.DataFrame({"L0": [94.5]}, index=idx_h),
        ac_line_loading_pct=pd.DataFrame({"L0": [98.0]}, index=idx_h),
        bus_vm_pu=pd.DataFrame({"B0": [1.00], "B1": [1.00]}, index=idx_h),
    )

    audit_df, buses_df = _build_h4_audit_tables(
        grid=mock_grid,
        sw=mock_sw,
        cfg=mock_cfg,
        cases=[("+PST", 1.00, ac_100), ("+PST", 0.95, ac_095)],
    )
    assert audit_df["s_max_pu"].dtype == np.float64
    assert buses_df["s_max_pu"].dtype == np.float64
    assert int((audit_df["s_max_pu"] == 0.95).sum()) == 1
    assert int((audit_df["s_max_pu"] == 1.0).sum()) == 1
