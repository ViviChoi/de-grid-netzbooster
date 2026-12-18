"""Page 1: Germany Congestion & Netzbooster Cockpit (Entry Point)."""
from __future__ import annotations

import html
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_APP_DIR = Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import utils  # noqa: E402

st.set_page_config(
    page_title="DE EHV Grid & Netzbooster Cockpit",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _render_verdict_card(row: pd.Series) -> None:
    verdict = str(row["verdict"]).upper()
    verdict_esc = html.escape(verdict)
    badge_cls = {
        "PASS": "verdict-badge-pass",
        "MIXED": "verdict-badge-mixed",
        "FAIL": "verdict-badge-fail",
    }.get(verdict, "verdict-badge-mixed")

    hid = html.escape(str(row["hypothesis_id"]))
    title = html.escape(str(row["title"]))
    headline = html.escape(str(row["headline_metric"]))
    secondary = html.escape(str(row["secondary_metric"]))
    evidence = html.escape(str(row["evidence_summary"]))
    caveat = html.escape(str(row["caveat"]))

    st.markdown(
        f"""
        <div class="verdict-card">
            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:0.5rem; margin-bottom:0.4rem;">
                <span style="font-weight:700; font-size:0.98rem; color:#0F4C81;">{hid} · {title}</span>
                <span class="{badge_cls}" style="flex-shrink:0;">{verdict_esc}</span>
            </div>
            <div style="font-size:0.94rem; font-weight:700; color:#111827; margin-bottom:0.25rem;">
                {headline}
            </div>
            <div style="font-size:0.84rem; font-weight:600; color:#475569; margin-bottom:0.45rem;">
                {secondary}
            </div>
            <div style="font-size:0.83rem; color:#334155; line-height:1.42; margin-bottom:0.4rem;">
                {evidence}
            </div>
            <div style="font-size:0.77rem; color:#64748B; border-top:1px dashed #CBD5E1; padding-top:0.3rem;">
                <strong>Caveat:</strong> {caveat}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    utils.render_sidebar_context()
    utils.render_honesty_banner()

    st.title("Germany EHV Congestion, Redispatch 2.0 & Netzbooster Cockpit")
    st.markdown(
        "Quantifying the physical cost of Germany's single-zone (**DE-LU**) copper-plate market clearing "
        "on the **380/220 kV SimBench EHV grid** across **168 contiguous high-wind hours**, and benchmarking "
        "**Redispatch 2.0**, **phase-shifting transformers (PSTs)**, and **250 MW Netzbooster storage** "
        "under full **N-1 SCLOPF** and **AC power flow** verification."
    )

    kpis_doc = utils.load_kpis()
    k = kpis_doc["kpis"]
    h4 = kpis_doc["h4_audit"]
    hyp_df = utils.load_hypotheses()
    mb_df = utils.load_mode_b_dispatch()

    # -----------------------------------------------------------------------
    # Headline KPI Cards (5 metrics)
    # -----------------------------------------------------------------------
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        st.metric(
            label="Copper-Plate Peak AC Loading",
            value=utils.fmt_pct(k["stage2_max_ac_loading_pct"]),
            delta=f"{int(k['stage2_overloaded_hours'])}/168h overloaded · {k['stage2_peak_hour_n1_worst_ac_loading_pct']:.1f}% worst N-1",
            delta_color="inverse",
        )
    with c2:
        st.metric(
            label="Pure Redispatch 2.0 Cost (168h)",
            value=utils.fmt_eur(k["scenario_a_cost_eur"]),
            delta=f"{utils.fmt_mwh(k['scenario_a_wind_curtailment_mwh'])} curtailed",
            delta_color="off",
        )
    with c3:
        st.metric(
            label="+PST Savings vs Redispatch 2.0",
            value=utils.fmt_eur(-k["scenario_b_savings_vs_a_eur"]),
            delta=f"-{k['scenario_b_savings_vs_a_pct']:.2f}% cost · -{utils.fmt_mwh(k['scenario_b_curtailment_avoided_mwh'])} (-{k['scenario_b_curtailment_avoided_pct']:.1f}%)",
            delta_color="inverse",
        )
    with c4:
        winner = k["scenario_c_winner"]
        st.metric(
            label="+Netzbooster 2h Savings vs +PST",
            value=utils.fmt_eur(-winner["savings_vs_b_eur"]),
            delta=f"-{winner['savings_vs_b_pct']:.2f}% · €{winner['savings_per_mw_eur_week']:.0f}/MW·wk ({winner['site_id']} 500 MWh)",
            delta_color="inverse",
        )
    with c5:
        ov_100 = h4["netzbooster_100"]["ac_overloaded_line_instances"]
        ov_095 = h4["netzbooster_095"]["ac_overloaded_line_instances"]
        st.metric(
            label="168h AC Verification Convergence",
            value=utils.fmt_pct(h4["netzbooster_100"]["ac_convergence_rate_pct"], 1),
            delta=f"{ov_100:,} → {ov_095:,} AC line overloads @ 95%",
            delta_color="off",
        )

    # -----------------------------------------------------------------------
    # Hypothesis Verdict Scorecard (H1-H4)
    # -----------------------------------------------------------------------
    st.subheader("Falsifiable Hypotheses Scorecard (H1–H4)")
    col_l, col_r = st.columns(2)
    for idx, (_, row) in enumerate(hyp_df.iterrows()):
        with col_l if idx % 2 == 0 else col_r:
            _render_verdict_card(row)

    # -----------------------------------------------------------------------
    # 4-Scenario Cost & Wind Curtailment Breakdown (168h Mode B)
    # -----------------------------------------------------------------------
    st.subheader("168-Hour Scenario Breakdown: Redispatch Cost Components & Wind Curtailment")
    agg = (
        mb_df.groupby("scenario", as_index=False)
        .agg(
            market_cost_eur=("market_cost_eur", "sum"),
            redispatch_cost_eur=("redispatch_cost_eur", "sum"),
            up_redispatch_cost_eur=("up_redispatch_cost_eur", "sum"),
            down_redispatch_cost_eur=("down_redispatch_cost_eur", "sum"),
            curtailment_cost_eur=("curtailment_cost_eur", "sum"),
            bess_degradation_cost_eur=("bess_degradation_cost_eur", "sum"),
            bess_loss_cost_eur=("bess_loss_cost_eur", "sum"),
            curtailed_wind_mwh=("curtailed_wind_mw", "sum"),
            thermal_up_mwh=("thermal_up_mw", "sum"),
            thermal_down_mwh=("thermal_down_mw", "sum"),
            max_dc_loading_pct=("max_dc_loading_pct", "max"),
            max_ac_loading_pct=("max_ac_loading_pct", "max"),
        )
    )
    order_map = {name: i for i, name in enumerate(utils.MODE_B_SCENARIO_ORDER)}
    agg["_order"] = agg["scenario"].map(order_map)
    agg = agg.sort_values("_order").drop(columns="_order").reset_index(drop=True)
    agg["bess_ops_loss_eur"] = agg["bess_degradation_cost_eur"] + agg["bess_loss_cost_eur"]

    chart_l, chart_r = st.columns(2)

    with chart_l:
        rd_only = agg[agg["scenario"] != "Copper-Plate"].copy()
        fig_cost = go.Figure()
        components = [
            ("Upward Redispatch (€)", "up_redispatch_cost_eur", utils.OKABE_ITO["blue"]),
            ("Downward Redispatch (€)", "down_redispatch_cost_eur", utils.OKABE_ITO["sky"]),
            ("Wind Curtailment (€)", "curtailment_cost_eur", utils.OKABE_ITO["amber"]),
            ("BESS Degradation + Loss (€)", "bess_ops_loss_eur", utils.OKABE_ITO["purple"]),
        ]
        for label, col_name, color in components:
            fig_cost.add_trace(
                go.Bar(
                    name=label,
                    x=rd_only["scenario"],
                    y=rd_only[col_name] / 1e6,
                    marker_color=color,
                    hovertemplate=f"<b>%{{x}}</b><br>{label}: €%{{y:,.2f}}M<extra></extra>",
                )
            )

        fig_cost.update_layout(barmode="stack")
        # Annotate total cost on top of each bar
        for _, r in rd_only.iterrows():
            total_m = float(r["redispatch_cost_eur"]) / 1e6
            fig_cost.add_annotation(
                x=r["scenario"],
                y=total_m,
                text=f"€{total_m:.2f}M",
                showarrow=False,
                yshift=10,
                font={"size": 11, "color": "#111827", "weight": "bold"},
            )

        utils.apply_plotly_style(
            fig_cost,
            title="168h Redispatch 2.0 Cost Stack by Scenario (Excl. Copper-Plate €0*)",
            height=430,
            yaxis_title="168h Redispatch Cost (Million EUR)",
        )
        fig_cost.update_yaxes(range=[0, float(rd_only["redispatch_cost_eur"].max() / 1e6) * 1.15])
        st.plotly_chart(fig_cost, width="stretch", theme=None)
        st.caption(
            f"*Copper-Plate single-zone clearing has €0 redispatch cost (wholesale market cost "
            f"{utils.fmt_eur_compact(k['stage1_market_cost_eur'])}) because all line limits are ignored, "
            f"causing {k['stage2_max_ac_loading_pct']:.2f}% AC overload."
        )

    with chart_r:
        fig_curt = go.Figure()
        fig_curt.add_trace(
            go.Bar(
                name="Wind Curtailed (GWh)",
                x=agg["scenario"],
                y=agg["curtailed_wind_mwh"] / 1e3,
                marker_color=[utils.SCENARIO_COLORS[s] for s in agg["scenario"]],
                text=[f"{v / 1e3:.2f} GWh" for v in agg["curtailed_wind_mwh"]],
                textposition="outside",
                yaxis="y",
                hovertemplate="<b>%{x}</b><br>Wind Curtailed: %{y:,.2f} GWh<extra></extra>",
            )
        )
        fig_curt.add_trace(
            go.Scatter(
                name="Peak 168h AC Line Loading (%)",
                x=agg["scenario"],
                y=agg["max_ac_loading_pct"],
                mode="lines+markers+text",
                line={"color": utils.OKABE_ITO["charcoal"], "width": 2.4, "dash": "dot"},
                marker={"size": 9, "color": utils.OKABE_ITO["charcoal"], "symbol": "diamond"},
                text=[f"{v:.1f}%" for v in agg["max_ac_loading_pct"]],
                textposition="top center",
                yaxis="y2",
                hovertemplate="<b>%{x}</b><br>Peak AC Loading: %{y:.2f}%<extra></extra>",
            )
        )
        utils.apply_plotly_style(
            fig_curt,
            title="Wind Curtailment (GWh) vs Peak 168h AC Line Loading (%)",
            height=430,
        )
        fig_curt.update_layout(
            yaxis={
                "title": "Wind Curtailed (GWh)",
                "range": [0, max(agg["curtailed_wind_mwh"] / 1e3) * 1.22],
                "showgrid": True,
                "gridcolor": "#F1F5F9",
            },
            yaxis2={
                "title": "Peak AC Line Loading (%)",
                "overlaying": "y",
                "side": "right",
                "range": [0, max(agg["max_ac_loading_pct"]) * 1.18],
                "showgrid": False,
            },
        )
        st.plotly_chart(fig_curt, width="stretch", theme=None)
        st.caption(
            "All N-1 SCLOPF scenarios strictly enforce <=100.0% DC N-1 limits; "
            "residual ~130% peak AC loading stems from reactive Q & slack loss pickup (H4)."
        )

    # -----------------------------------------------------------------------
    # Formatted 5-Scenario Summary Table
    # -----------------------------------------------------------------------
    st.subheader("Complete 168-Hour Quantitative Comparison")
    display_df = pd.DataFrame(
        {
            "Scenario": agg["scenario"],
            "Redispatch Cost (€)": agg["redispatch_cost_eur"].map(lambda x: utils.fmt_eur(x)),
            "Thermal Up (MWh)": agg["thermal_up_mwh"].map(lambda x: f"{x:,.0f}"),
            "Thermal Down (MWh)": agg["thermal_down_mwh"].map(lambda x: f"{x:,.0f}"),
            "Wind Curtailed (MWh)": agg["curtailed_wind_mwh"].map(lambda x: f"{x:,.1f}"),
            "Max DC Loading (%)": agg["max_dc_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Peak AC Loading (%)": agg["max_ac_loading_pct"].map(lambda x: f"{x:.2f}%"),
        }
    )
    st.dataframe(display_df, width="stretch", hide_index=True)

    utils.render_footer()


if __name__ == "__main__":
    main()
