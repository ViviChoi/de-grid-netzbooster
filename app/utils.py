"""Lightweight UI utilities, cached data loaders, and Plotly styling for the DE EHV Cockpit.

STRICT DEPENDENCY BOUNDARY:
This module and all files under ``app/`` MUST ONLY import Python stdlib plus
``streamlit``, ``pandas``, ``pyarrow``, ``plotly``, and ``numpy`` (matching root
``requirements.txt``). NEVER import ``pypsa``, ``pandapower``, ``simbench``,
``highspy``, ``scipy``, ``yaml``, or ``dotenv``.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
PROCESSED_DIR = ROOT_DIR / "data" / "processed"

HONESTY_BANNER_TEXT = (
    "Stylized Open German EHV Benchmark (SimBench 1-EHV-mixed) · "
    "PyPSA SCLOPF + AC Power Flow Verified — NOT confidential TSO SCADA topology"
)

FOOTER_TEXT = (
    "Grid: Open SimBench EHV (Fraunhofer IEE). "
    "Engine: PyPSA (SCLOPF), pandapower (AC PF) & HiGHS. "
    "MIT License — https://github.com/ViviChoi/de-grid-netzbooster"
)

# Okabe-Ito colorblind-safe palette + semantic grid colors
OKABE_ITO = {
    "navy": "#0F4C81",
    "blue": "#0072B2",
    "sky": "#56B4E9",
    "green": "#009E73",
    "amber": "#E69F00",
    "vermilion": "#D55E00",
    "crimson": "#991B1B",
    "purple": "#CC79A7",
    "slate": "#64748B",
    "charcoal": "#111827",
}

SCENARIO_COLORS = {
    "Copper-Plate": OKABE_ITO["vermilion"],
    "Redispatch 2.0": OKABE_ITO["amber"],
    "+PST": OKABE_ITO["blue"],
    "+Netzbooster": OKABE_ITO["green"],
    "+Netzbooster (1h)": OKABE_ITO["sky"],
    "+Netzbooster (2h)": OKABE_ITO["green"],
}

MODE_A_SCENARIO_ORDER = ["Copper-Plate", "Redispatch 2.0", "+PST", "+Netzbooster"]
MODE_B_SCENARIO_ORDER = [
    "Copper-Plate",
    "Redispatch 2.0",
    "+PST",
    "+Netzbooster (1h)",
    "+Netzbooster (2h)",
]

# Verbatim public German benchmark context mirrored from config/benchmarks_de_grid.yaml
# so the Streamlit Cloud app never requires PyYAML at runtime.
DE_BENCHMARK_CONTEXT: dict[str, Any] = {
    "metadata": {
        "benchmark_name": "Stylized Open German EHV Benchmark (SimBench 1-EHV-mixed--0-sw)",
        "honesty_notice": HONESTY_BANNER_TEXT,
        "scale_caveat": (
            "This repository models 168 contiguous high-wind hours on an open 571-bus "
            "380/220 kV benchmark grid. Do NOT extrapolate 168-hour simulation totals "
            "directly to national annual German Redispatch 2.0 figures."
        ),
    },
    "german_redispatch_context": {
        "regulatory_framework": "EnWG §§ 13, 13a & NABEG 2.0 (Redispatch 2.0, active since Oct 2021)",
        "structural_driver": (
            "High onshore/offshore wind concentration in Northern Germany versus major "
            "industrial and urban load centers in Southern and Western Germany, combined "
            "with delayed North-South corridor expansion."
        ),
        "annual_national_scale": {
            "year_2022_cost_eur_bn_approx": 4.2,
            "year_2023_volume_twh_approx": 34.0,
            "year_2023_res_curtailment_twh_approx": 19.0,
            "year_2023_thermal_redispatch_twh_approx": 14.5,
            "year_2023_cost_eur_bn_approx": 3.1,
            "year_2024_cost_eur_bn_approx": 2.95,
            "notes": (
                "Rounded public national totals across all German TSOs and DSOs (100+ kW "
                "scope under Redispatch 2.0). Reported figures vary slightly across "
                "reporting cutoffs (e.g., ~3.1 to ~3.3 bn EUR in 2023 depending on "
                "transitional settlement scope)."
            ),
        },
        "sources": [
            {
                "name": "Bundesnetzagentur / SMARD.de",
                "url": "https://www.smard.de/",
                "scope": "German electricity market & grid congestion management (Netzengpassmanagement) statistics",
            },
            {
                "name": "Netztransparenz.de",
                "url": "https://www.netztransparenz.de/",
                "scope": "German TSO Redispatch 2.0 transparency & settlement reporting",
            },
            {
                "name": "Energy-Charts (Fraunhofer ISE)",
                "url": "https://energy-charts.info/",
                "scope": "Public German generation, wind curtailment, and wholesale price context",
            },
        ],
    },
    "netzbooster_context": {
        "regulatory_classification": "Storage-as-Transmission Asset (SATA / Netzbetriebsmittel)",
        "commercial_arbitrage_allowed": False,
        "regulatory_note": (
            "Under German energy regulation (EnWG / NEP), TSO-operated Netzbooster "
            "facilities act strictly as regulated grid-stabilizing infrastructure "
            "(preventive/curative congestion and N-1 contingency relief) and are barred "
            "from commercial energy-market arbitrage."
        ),
        "reference_pilot": {
            "name": "TransnetBW Netzbooster Kupferzell",
            "location": "Kupferzell, Baden-Württemberg (Germany)",
            "tso": "TransnetBW",
            "rated_power_mw": 250.0,
            "energy_capacity_mwh": 250.0,
            "duration_h": 1.0,
            "role": (
                "Rapid post-contingency absorption/injection enabling higher utilization "
                "of existing North-South transmission corridors and lower preventive "
                "thermal redispatch."
            ),
            "public_milestones": [
                "2019: Concept anchored in German Network Development Plan (Netzentwicklungsplan)",
                "2024-06: Construction groundbreaking in Kupferzell (supplier: Fluence)",
            ],
        },
        "broader_tso_context": (
            "Additional grid-booster concepts have been evaluated in German Network "
            "Development Plans across TSOs (including TenneT and 50Hertz/Amprion) as "
            "bridging infrastructure alongside HVDC/AC line reinforcement."
        ),
    },
    "benchmark_scale_caveats": [
        "Horizon: 168 contiguous high-wind hours (SimBench week 2855..3022) vs 8,760h annual national Germany.",
        "Grid model: Open Fraunhofer IEE SimBench 1-EHV-mixed--0-sw (571 buses) vs confidential 4-TSO SCADA topology.",
        "Cost schedule: Stylized transparent EUR/MWh marginal & redispatch tariffs (config.yaml) vs plant-specific statutory settlements.",
        "Physics: Preventive DC-SCLOPF (Top-10 meshed N-1 outages) verified via full AC Newton-Raphson PF, not full non-linear AC-MINLP.",
        "Market boundary: Single-zone DE-LU copper-plate model without cross-border flow-based market coupling.",
    ],
}


# ---------------------------------------------------------------------------
# Cached Data Loaders (data/processed/)
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def load_kpis() -> dict[str, Any]:
    path = PROCESSED_DIR / "kpis_summary.json"
    return json.loads(path.read_text(encoding="utf-8"))


@st.cache_data(show_spinner=False)
def load_hypotheses() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "hypotheses_verdicts.parquet")


@st.cache_data(show_spinner=False)
def load_topology_buses() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "topology_buses.parquet")


@st.cache_data(show_spinner=False)
def load_topology_lines() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "topology_lines.parquet")


@st.cache_data(show_spinner=False)
def load_stress_week_inputs() -> pd.DataFrame:
    df = pd.read_parquet(PROCESSED_DIR / "stress_week_inputs.parquet")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


@st.cache_data(show_spinner=False)
def load_mode_a_summary() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "mode_a_summary.parquet")


@st.cache_data(show_spinner=False)
def load_mode_a_lines() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "mode_a_peak_n1_lines.parquet")


@st.cache_data(show_spinner=False)
def load_mode_a_buses() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "mode_a_peak_n1_buses.parquet")


@st.cache_data(show_spinner=False)
def load_mode_b_dispatch() -> pd.DataFrame:
    df = pd.read_parquet(PROCESSED_DIR / "mode_b_hourly_dispatch.parquet")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


@st.cache_data(show_spinner=False)
def load_siting_comparison() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "siting_comparison.parquet")


@st.cache_data(show_spinner=False)
def load_dc_vs_ac_audit() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "dc_vs_ac_audit.parquet")


@st.cache_data(show_spinner=False)
def load_dc_vs_ac_buses() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED_DIR / "dc_vs_ac_buses.parquet")


# ---------------------------------------------------------------------------
# Formatting Helpers
# ---------------------------------------------------------------------------

def fmt_eur(value: float, decimals: int = 0) -> str:
    sign = "-" if value < 0 else ""
    abs_val = abs(float(value))
    return f"{sign}€{abs_val:,.{decimals}f}"


def fmt_eur_compact(value: float) -> str:
    sign = "-" if value < 0 else ""
    abs_val = abs(float(value))
    if abs_val >= 1e6:
        return f"{sign}€{abs_val / 1e6:.2f}M"
    if abs_val >= 1e3:
        return f"{sign}€{abs_val / 1e3:.1f}k"
    return f"{sign}€{abs_val:.0f}"


def fmt_mwh(value: float, decimals: int = 1) -> str:
    return f"{float(value):,.{decimals}f} MWh"


def fmt_mw(value: float, decimals: int = 1) -> str:
    return f"{float(value):,.{decimals}f} MW"


def fmt_pct(value: float, decimals: int = 2) -> str:
    return f"{float(value):,.{decimals}f}%"


# ---------------------------------------------------------------------------
# Plotly & Visual Helpers
# ---------------------------------------------------------------------------

def apply_plotly_style(
    fig: go.Figure,
    title: str | None = None,
    height: int = 440,
    legend_top: bool = True,
    xaxis_title: str | None = None,
    yaxis_title: str | None = None,
) -> go.Figure:
    """Apply clean plotly_white TSO cockpit theme with horizontal top legend."""
    layout_kwargs: dict[str, Any] = {
        "template": "plotly_white",
        "height": height,
        "font": {
            "family": "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
            "size": 12,
            "color": "#1F2937",
        },
        "plot_bgcolor": "#FFFFFF",
        "paper_bgcolor": "#FFFFFF",
        "hoverlabel": {
            "bgcolor": "#FFFFFF",
            "bordercolor": "#CBD5E1",
            "font": {"color": "#1F2937", "size": 12},
        },
    }
    if title:
        layout_kwargs["title"] = {
            "text": title,
            "x": 0.0,
            "xanchor": "left",
            "y": 0.98,
            "yanchor": "top",
            "font": {"size": 15, "color": "#0F172A"},
        }
    if legend_top:
        layout_kwargs["legend"] = {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "left",
            "x": 0.0,
            "bgcolor": "rgba(255,255,255,0.88)",
            "font": {"size": 11},
        }
        layout_kwargs["margin"] = {"l": 56, "r": 24, "t": 100 if title else 52, "b": 48}
    else:
        layout_kwargs["margin"] = {"l": 56, "r": 24, "t": 54 if title else 28, "b": 48}

    fig.update_layout(**layout_kwargs)
    if xaxis_title:
        fig.update_xaxes(title_text=xaxis_title, showgrid=True, gridcolor="#F1F5F9")
    else:
        fig.update_xaxes(showgrid=True, gridcolor="#F1F5F9")
    if yaxis_title:
        fig.update_yaxes(title_text=yaxis_title, showgrid=True, gridcolor="#F1F5F9")
    else:
        fig.update_yaxes(showgrid=True, gridcolor="#F1F5F9")
    return fig


def loading_bucket_specs() -> list[dict[str, Any]]:
    """Colorblind-safe green/amber/red + width/dash specs for EHV branch loading."""
    return [
        {
            "key": "light",
            "label": "< 50% (Light)",
            "color": "#94A3B8",
            "width": 1.1,
            "dash": "solid",
            "opacity": 0.48,
        },
        {
            "key": "normal",
            "label": "50% – 85% (Normal)",
            "color": OKABE_ITO["green"],
            "width": 2.0,
            "dash": "solid",
            "opacity": 0.85,
        },
        {
            "key": "warning",
            "label": "85% – 100% (Near Limit)",
            "color": OKABE_ITO["amber"],
            "width": 2.9,
            "dash": "solid",
            "opacity": 0.95,
        },
        {
            "key": "overload",
            "label": "100% – 150% (Overloaded)",
            "color": OKABE_ITO["vermilion"],
            "width": 4.0,
            "dash": "solid",
            "opacity": 0.98,
        },
        {
            "key": "severe",
            "label": "> 150% (Severe Overload)",
            "color": OKABE_ITO["crimson"],
            "width": 5.2,
            "dash": "solid",
            "opacity": 1.0,
        },
        {
            "key": "outaged",
            "label": "Tripped N-1 Outage",
            "color": OKABE_ITO["charcoal"],
            "width": 4.5,
            "dash": "dash",
            "opacity": 1.0,
        },
    ]


def classify_line_bucket(loading_pct: float, is_outaged: bool) -> str:
    if is_outaged:
        return "outaged"
    if loading_pct > 150.0:
        return "severe"
    if loading_pct > 100.0 + 1e-6:
        return "overload"
    if loading_pct >= 85.0:
        return "warning"
    if loading_pct >= 50.0:
        return "normal"
    return "light"


# ---------------------------------------------------------------------------
# Shared UI Chrome (CSS, Honesty Banner, Footer)
# ---------------------------------------------------------------------------

def inject_custom_css() -> None:
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 3.3rem !important;
            padding-bottom: 2.0rem;
            max-width: 1440px;
        }
        .honesty-banner {
            background-color: #F0F5FA;
            border-left: 5px solid #0F4C81;
            border-top: 1px solid #D6E2EE;
            border-right: 1px solid #D6E2EE;
            border-bottom: 1px solid #D6E2EE;
            border-radius: 6px;
            padding: 0.65rem 1rem;
            margin-bottom: 1rem;
            color: #1F2937;
            font-size: 0.90rem;
        }
        .honesty-banner strong {
            color: #0F4C81;
        }
        .honesty-sub {
            color: #475569;
            font-size: 0.80rem;
            margin-top: 0.2rem;
        }
        div[data-testid="stMetric"] {
            background-color: #F6F8FA;
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            padding: 0.72rem 0.88rem;
            height: 100%;
        }
        div[data-testid="stMetric"] * {
            white-space: normal !important;
            overflow: visible !important;
            text-overflow: unset !important;
        }
        div[data-testid="stMetric"] label,
        div[data-testid="stMetricLabel"] p {
            font-size: 0.78rem !important;
            color: #475569;
            font-weight: 600;
            line-height: 1.25 !important;
        }
        div[data-testid="stMetricValue"],
        div[data-testid="stMetricValue"] > div {
            font-size: 1.35rem !important;
            line-height: 1.25 !important;
        }
        div[data-testid="stMetricDelta"],
        div[data-testid="stMetricDelta"] > div {
            font-size: 0.76rem !important;
            line-height: 1.25 !important;
        }
        .verdict-card {
            background-color: #F6F8FA;
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            padding: 0.9rem 1.05rem;
            margin-bottom: 0.75rem;
            min-height: 185px;
        }
        .verdict-badge-pass {
            display: inline-block;
            background-color: #E6F6F1;
            color: #007A59;
            border: 1px solid #009E73;
            font-weight: 700;
            font-size: 0.74rem;
            padding: 0.12rem 0.55rem;
            border-radius: 999px;
            letter-spacing: 0.03em;
        }
        .verdict-badge-mixed {
            display: inline-block;
            background-color: #FEF5E6;
            color: #A66E00;
            border: 1px solid #E69F00;
            font-weight: 700;
            font-size: 0.74rem;
            padding: 0.12rem 0.55rem;
            border-radius: 999px;
            letter-spacing: 0.03em;
        }
        .verdict-badge-fail {
            display: inline-block;
            background-color: #FDECE6;
            color: #A84300;
            border: 1px solid #D55E00;
            font-weight: 700;
            font-size: 0.74rem;
            padding: 0.12rem 0.55rem;
            border-radius: 999px;
            letter-spacing: 0.03em;
        }
        .cockpit-footer {
            margin-top: 2.0rem;
            padding-top: 0.75rem;
            border-top: 1px solid #E2E8F0;
            color: #64748B;
            font-size: 0.80rem;
            display: flex;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 0.5rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_honesty_banner() -> None:
    inject_custom_css()
    st.markdown(
        f"""
        <div class="honesty-banner">
            <strong>{HONESTY_BANNER_TEXT}</strong>
            <div class="honesty-sub">
                571 Buses (380/220 kV) · 849 Lines · 3 Corridor PSTs (±15°) ·
                168h Stress Week (SimBench Hours 2855–3022) · Peak Wind Hour 96 (8,067 MW Wind)
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_sidebar_context() -> None:
    with st.sidebar:
        st.markdown("### DE EHV Grid Cockpit")
        st.caption(
            "Open Fraunhofer IEE **SimBench `1-EHV-mixed--0-sw`** benchmark: "
            "comparing unconstrained DE-LU copper-plate clearing against N-1 SCLOPF, "
            "PST flow control, and a 250 MW Netzbooster BESS."
        )
        st.markdown(
            "**Simulation Scope**\n"
            "- Horizon: `168h` (2016-04-29 to 2016-05-05)\n"
            "- Scaling: `1.0x` wind, `1.0x` load\n"
            "- North wind share: `97.6%`\n"
            "- Contingencies: Top-10 meshed N-1 outages\n"
            "- AC check: 100% `pandapower` / PyPSA PF"
        )


def render_footer() -> None:
    st.markdown(
        f"""
        <div class="cockpit-footer">
            <span>{FOOTER_TEXT}</span>
            <span>Open Benchmark · Reproducible Offline Pipeline + Pre-Computed Cloud Cockpit</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
