"""Page 5: Grid Operator's Notes, Top-5 N-1 Post-Mortem & Reality Check."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import utils  # noqa: E402

st.set_page_config(
    page_title="Operator Notes & Reality Check | DE EHV Cockpit",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="expanded",
)


def main() -> None:
    utils.render_sidebar_context()
    utils.render_honesty_banner()

    st.title("Grid Operator's Notes & Reality Check")
    st.markdown(
        "Technical post-mortem of the **Top-5 most severe N-1 contingencies** in the benchmark grid, "
        "macro context from Germany's **Redispatch 2.0** and **Netzbooster** framework, and "
        "explicit modeling boundaries separating this open study from confidential TSO operations."
    )

    kpis_doc = utils.load_kpis()
    summary_df = utils.load_mode_a_summary()
    top5 = pd.DataFrame(kpis_doc["top5_n1_contingencies"])
    ctx = utils.DE_BENCHMARK_CONTEXT
    rd_ctx = ctx["german_redispatch_context"]
    rd_scale = rd_ctx["annual_national_scale"]
    nb_ctx = ctx["netzbooster_context"]
    pilot = nb_ctx["reference_pilot"]

    # =======================================================================
    # SECTION 1: TOP-5 CRITICAL N-1 CONTINGENCY POST-MORTEM
    # =======================================================================
    st.subheader("1. Top-5 Critical N-1 Contingencies (Peak Wind Hour 96 Post-Mortem)")

    # Pivot Mode A mitigated AC max loading for the top 5 outages
    piv = summary_df.pivot(index="outage_id", columns="scenario", values="max_loading_pct")
    cp_ov = summary_df[summary_df["scenario"] == "Copper-Plate"].set_index("outage_id")["overloaded_line_count"]
    top5["cp_ac_overload_count"] = top5["outage_line"].map(cp_ov).astype(int)
    top5["rd_ac_max_pct"] = top5["outage_line"].map(piv["Redispatch 2.0"])
    top5["pst_ac_max_pct"] = top5["outage_line"].map(piv["+PST"])
    top5["nb_ac_max_pct"] = top5["outage_line"].map(piv["+Netzbooster"])

    fig_top5 = go.Figure()
    for col, label, color in [
        ("n1_ac_max_loading_pct", "Copper-Plate N-1 AC (%)", utils.SCENARIO_COLORS["Copper-Plate"]),
        ("rd_ac_max_pct", "Redispatch 2.0 N-1 AC (%)", utils.SCENARIO_COLORS["Redispatch 2.0"]),
        ("pst_ac_max_pct", "+PST N-1 AC (%)", utils.SCENARIO_COLORS["+PST"]),
        ("nb_ac_max_pct", "+Netzbooster N-1 AC (%)", utils.SCENARIO_COLORS["+Netzbooster"]),
    ]:
        fig_top5.add_trace(
            go.Bar(
                name=label,
                x=top5["outage_line"],
                y=top5[col],
                marker_color=color,
                text=[f"{v:.1f}%" for v in top5[col]],
                textposition="outside",
                hovertemplate="<b>%{x}</b><br>" + label + ": %{y:.2f}%<extra></extra>",
            )
        )
    fig_top5.add_hline(
        y=100.0,
        line_width=1.6,
        line_dash="dash",
        line_color=utils.OKABE_ITO["charcoal"],
    )
    fig_top5.add_trace(
        go.Scatter(
            x=[top5["outage_line"].iloc[0], top5["outage_line"].iloc[-1]],
            y=[100.0, 100.0],
            mode="lines",
            name="100% Thermal Rating",
            line={"color": utils.OKABE_ITO["charcoal"], "width": 1.6, "dash": "dash"},
            hoverinfo="skip",
        )
    )
    fig_top5.update_layout(barmode="group")
    utils.apply_plotly_style(
        fig_top5,
        title="Peak-Hour Worst N-1 AC Branch Loading: Copper-Plate vs Mitigated Scenarios",
        height=410,
        yaxis_title="Max N-1 AC Loading (%)",
    )
    fig_top5.update_yaxes(range=[0, float(top5["n1_ac_max_loading_pct"].max()) * 1.15])
    st.plotly_chart(fig_top5, width="stretch", theme=None)

    postmortem_tbl = pd.DataFrame(
        {
            "Rank": top5["rank"],
            "Outaged Line": top5["outage_line"],
            "Terminals": top5["bus0"] + " ↔ " + top5["bus1"],
            "Corridor": top5["corridor_type"],
            "s_nom (MVA)": top5["s_nom_mva"].map(lambda x: f"{x:,.1f}"),
            "Base N-0 AC (%)": top5["base_ac_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Copper-Plate N-1 DC (%)": top5["n1_dc_max_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Copper-Plate N-1 AC (%)": top5["n1_ac_max_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Worst Overloaded Branch": top5["worst_branch"],
            "DC Overloaded Branches": top5["n1_dc_overload_count"],
            "AC Overloaded Branches": top5["cp_ac_overload_count"],
            "Redispatch 2.0 AC (%)": top5["rd_ac_max_pct"].map(lambda x: f"{x:.2f}%"),
            "+Netzbooster AC (%)": top5["nb_ac_max_pct"].map(lambda x: f"{x:.2f}%"),
        }
    )
    st.dataframe(postmortem_tbl, width="stretch", hide_index=True)
    rank1 = top5.iloc[0]
    st.caption(
        "**Operator Takeaway:** All Top-5 worst N-1 faults sit on the **Northern wind export corridor**. "
        f"Tripping **`{rank1['outage_line']}`** (`{rank1['bus0']} ↔ {rank1['bus1']}`, `{rank1['s_nom_mva']:.1f} MVA`) "
        f"dumps loop flow onto parallel **`{rank1['worst_branch'].replace('Line:', '')}`**, spiking AC loading to "
        f"**`{rank1['n1_ac_max_loading_pct']:.2f}%`** (`{rank1['n1_dc_max_loading_pct']:.2f}%` DC) and overloading "
        f"`{int(rank1['cp_ac_overload_count'])}` AC branches (`{int(rank1['n1_dc_overload_count'])}` DC) under "
        "copper-plate clearing. Preventive N-1 SCLOPF keeps DC loading strictly `<= 100.0%` across all Top-10 "
        "outages; residual `123%–127%` AC loading occurs only on slack-adjacent lines (`EHV Line 410`/`426`) "
        "from single-slack active loss pickup and reactive Q flows (H4)."
    )

    st.divider()

    # =======================================================================
    # SECTION 2: GERMAN REDISPATCH 2.0 & NETZBOOSTER MACRO CONTEXT
    # =======================================================================
    st.subheader("2. German Industry Context: Redispatch 2.0 & Netzbooster Regulation")

    ctx_l, ctx_r = st.columns(2)
    with ctx_l:
        st.markdown("#### National German Redispatch 2.0 Scale")
        st.markdown(f"**Regulatory Basis:** `{rd_ctx['regulatory_framework']}`")
        st.markdown(rd_ctx["structural_driver"])

        m1, m2, m3 = st.columns(3)
        with m1:
            st.metric("2022 National Cost", f"~€{rd_scale['year_2022_cost_eur_bn_approx']:.1f} bn")
        with m2:
            st.metric(
                "2023 National Cost",
                f"~€{rd_scale['year_2023_cost_eur_bn_approx']:.1f} bn",
                delta=f"~{rd_scale['year_2023_volume_twh_approx']:.0f} TWh volume",
                delta_color="off",
            )
        with m3:
            st.metric("2024 National Cost", f"~€{rd_scale['year_2024_cost_eur_bn_approx']:.2f} bn")

        st.caption(
            f"2023 breakdown (rounded public Bundesnetzagentur / SMARD figures): "
            f"~{rd_scale['year_2023_res_curtailment_twh_approx']:.0f} TWh RES curtailment + "
            f"~{rd_scale['year_2023_thermal_redispatch_twh_approx']:.1f} TWh thermal redispatch. "
            f"{rd_scale['notes']}"
        )

        st.markdown("**Public Verification Sources:**")
        for src in rd_ctx["sources"]:
            st.markdown(f"- [{src['name']}]({src['url']}) — {src['scope']}")

    with ctx_r:
        st.markdown("#### Netzbooster Regulatory Role (SATA)")
        st.markdown(
            f"**Classification:** `{nb_ctx['regulatory_classification']}`  \n"
            f"**Commercial Energy Arbitrage Allowed:** `{'Yes' if nb_ctx['commercial_arbitrage_allowed'] else 'No (Strictly Prohibited)'}`"
        )
        st.markdown(nb_ctx["regulatory_note"])

        st.markdown(
            f"**Reference Real-World Pilot — {pilot['name']}:**\n"
            f"- **TSO / Location:** {pilot['tso']} · {pilot['location']}\n"
            f"- **Sizing:** `{pilot['rated_power_mw']:.0f} MW` / `{pilot['energy_capacity_mwh']:.0f} MWh` (`{pilot['duration_h']:.1f}h`)\n"
            f"- **Grid Function:** {pilot['role']}"
        )
        for ms in pilot["public_milestones"]:
            st.markdown(f"  - {ms}")
        st.caption(nb_ctx["broader_tso_context"])

    st.divider()

    # =======================================================================
    # SECTION 3: HONEST MODELING BOUNDARIES & SCALE CAVEATS
    # =======================================================================
    st.subheader("3. Honest Modeling Boundaries & Scale Caveats")
    st.warning(ctx["metadata"]["scale_caveat"])

    for idx, caveat in enumerate(ctx["benchmark_scale_caveats"], start=1):
        st.markdown(f"{idx}. {caveat}")

    st.markdown(
        "**Why This Matters for TSO Operations:** This workbench demonstrates full-stack engineering rigor "
        "— reproducing Germany's bidding-zone physics gap, solving N-1 SCLOPF with native PyPSA/HiGHS "
        "without custom PTDF hacks, quantifying SOC saturation honestly instead of cherry-picking single-hour "
        "BESS value, and verifying linear DC schedules under full AC power flow."
    )

    utils.render_footer()


if __name__ == "__main__":
    main()
