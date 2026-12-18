"""Page 3: Mode B — 168-Hour Stress Week & Battery SOC Reality."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import utils  # noqa: E402

st.set_page_config(
    page_title="168h Stress Week & SOC Reality | DE EHV Cockpit",
    page_icon="🔋",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _add_peak_marker(fig: go.Figure, peak_ts_str: str, label: str = "Peak Wind (h96)") -> None:
    """Use explicit shape + annotation to avoid Pandas Timestamp arithmetic quirks in add_vline."""
    fig.add_shape(
        type="line",
        x0=peak_ts_str,
        x1=peak_ts_str,
        y0=0,
        y1=1,
        yref="paper",
        line={"color": utils.OKABE_ITO["crimson"], "width": 1.5, "dash": "dash"},
    )
    fig.add_annotation(
        x=peak_ts_str,
        y=1.0,
        yref="paper",
        text=label,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        xshift=4,
        font={"size": 11, "color": utils.OKABE_ITO["crimson"]},
        bgcolor="rgba(255,255,255,0.85)",
    )


def main() -> None:
    utils.render_sidebar_context()
    utils.render_honesty_banner()

    st.title("168-Hour Stress Week & Netzbooster SOC Reality (Mode B)")
    st.markdown(
        "Full 7-day coupled time-series (**2016-04-29 to 2016-05-05**, SimBench hours `2855–3022`) "
        "testing **H2 (PST flow control)** and **H3 (1h vs 2h Netzbooster energy-conservation & "
        "multi-day SOC saturation)**."
    )

    sw_df = utils.load_stress_week_inputs()
    mb_df = utils.load_mode_b_dispatch()
    siting_df = utils.load_siting_comparison()
    kpis_doc = utils.load_kpis()

    peak_row = sw_df[sw_df["is_peak_wind_hour"]].iloc[0]
    peak_ts_str = pd.Timestamp(peak_row["timestamp"]).isoformat()
    peak_label = f"Peak Wind (h{int(peak_row['hour_idx'])})"
    north_share = float(kpis_doc["grid_stats"]["north_wind_share_pct"])

    nb1_meta = siting_df[(siting_df["duration_h"] == 1.0) & siting_df["is_best_for_duration"]].iloc[0]
    nb2_meta = siting_df[siting_df["is_overall_winner"]].iloc[0]
    nb1_site = str(nb1_meta["site_id"])
    nb2_site = str(nb2_meta["site_id"])
    nb1_dur = int(nb1_meta["duration_h"])
    nb2_dur = int(nb2_meta["duration_h"])
    nb1_buses = str(nb1_meta["buses"])
    nb1_p = float(nb1_meta["p_nom_mw"])
    nb1_e = float(nb1_meta["e_nom_mwh"])
    nb2_p = float(nb2_meta["p_nom_mw"])
    nb2_e = float(nb2_meta["e_nom_mwh"])
    nb1_sat = int(nb1_meta["hours_soc_saturated"])
    nb2_sat = int(nb2_meta["hours_soc_saturated"])
    nb2_empty = int(nb2_meta["hours_soc_empty"])
    nb2_full = int(nb2_meta["hours_soc_full"])
    winner_sav_pct = float(nb2_meta["savings_vs_b_pct"])

    # -----------------------------------------------------------------------
    # KPI Cards
    # -----------------------------------------------------------------------
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        total_wind_gwh = float(sw_df["total_wind_mw"].sum()) / 1e3
        st.metric(
            label="168h Wind Energy / Peak Output",
            value=f"{total_wind_gwh:,.1f} GWh",
            delta=f"Peak {peak_row['total_wind_mw']:,.0f} MW · {north_share:.1f}% North",
            delta_color="off",
        )
    with c2:
        st.metric(
            label="PST Curtailment Reduction (H2)",
            value=f"-{kpis_doc['kpis']['scenario_b_curtailment_avoided_pct']:.2f}%",
            delta=f"-{kpis_doc['kpis']['scenario_b_curtailment_avoided_mwh']:,.1f} MWh vs Redispatch 2.0",
            delta_color="inverse",
        )
    with c3:
        st.metric(
            label=f"{nb1_dur}h Netzbooster SOC Saturation (H3)",
            value=f"{nb1_sat} / 168 h",
            delta=f"{int(nb1_meta['hours_soc_empty'])}h empty · {int(nb1_meta['hours_soc_full'])}h full · {nb1_meta['efc']:.2f} EFC",
            delta_color="off",
        )
    with c4:
        st.metric(
            label=f"{nb2_dur}h Winner ({nb2_site}) Saturation (≥1 Unit)",
            value=f"{nb2_sat} / 168 h",
            delta=f"{nb2_empty}h empty · {nb2_full}h full · {nb2_meta['efc']:.2f} EFC",
            delta_color="off",
        )

    # -----------------------------------------------------------------------
    # Interactive Scenario Selector for Hourly Cost / Curtailment Overlay
    # -----------------------------------------------------------------------
    rd_scenarios = ["Redispatch 2.0", "+PST", "+Netzbooster (1h)", "+Netzbooster (2h)"]
    selected_scenarios = st.multiselect(
        "Scenarios displayed in hourly cost & curtailment curves",
        options=rd_scenarios,
        default=["Redispatch 2.0", "+PST", "+Netzbooster (2h)"],
    )
    if not selected_scenarios:
        selected_scenarios = ["Redispatch 2.0", "+PST"]

    # -----------------------------------------------------------------------
    # Chart 1: 168h Wind Generation vs Load Driver
    # -----------------------------------------------------------------------
    st.subheader("1. System Congestion Driver: Northern Wind Surge vs Load")
    fig_driver = go.Figure()
    fig_driver.add_trace(
        go.Scatter(
            x=sw_df["timestamp"],
            y=sw_df["total_load_mw"] / 1e3,
            name="Total German EHV Load (GW)",
            mode="lines",
            line={"color": utils.OKABE_ITO["slate"], "width": 2.0},
            hovertemplate="%{x|%b %d %H:%M}<br>Total Load: %{y:.2f} GW<extra></extra>",
        )
    )
    fig_driver.add_trace(
        go.Scatter(
            x=sw_df["timestamp"],
            y=sw_df["total_wind_mw"] / 1e3,
            name="Total Wind Output (GW)",
            mode="lines",
            fill="tozeroy",
            fillcolor="rgba(0, 114, 178, 0.14)",
            line={"color": utils.OKABE_ITO["blue"], "width": 2.4},
            hovertemplate="%{x|%b %d %H:%M}<br>Total Wind: %{y:.2f} GW<extra></extra>",
        )
    )
    fig_driver.add_trace(
        go.Scatter(
            x=sw_df["timestamp"],
            y=sw_df["north_wind_mw"] / 1e3,
            name=f"Northern Wind Output (GW, {north_share:.1f}% share)",
            mode="lines",
            line={"color": utils.OKABE_ITO["green"], "width": 1.8, "dash": "dot"},
            hovertemplate="%{x|%b %d %H:%M}<br>North Wind: %{y:.2f} GW<extra></extra>",
        )
    )
    _add_peak_marker(fig_driver, peak_ts_str, peak_label)
    utils.apply_plotly_style(
        fig_driver,
        title="168-Hour Wind Surge & System Load (GW)",
        height=340,
        yaxis_title="Power (GW)",
    )
    st.plotly_chart(fig_driver, width="stretch", theme=None)

    # -----------------------------------------------------------------------
    # Chart 2 & 3: Hourly Redispatch Cost & Wind Curtailment Side-by-Side
    # -----------------------------------------------------------------------
    st.subheader("2. Hourly Redispatch 2.0 Cost & Wind Curtailment Trajectories")
    col_cost, col_curt = st.columns(2)

    with col_cost:
        fig_cost = go.Figure()
        for sc in selected_scenarios:
            sub = mb_df[mb_df["scenario"] == sc]
            fig_cost.add_trace(
                go.Scatter(
                    x=sub["timestamp"],
                    y=sub["redispatch_cost_eur"] / 1e3,
                    name=sc,
                    mode="lines",
                    line={"color": utils.SCENARIO_COLORS[sc], "width": 2.1},
                    hovertemplate=f"<b>{sc}</b><br>%{{x|%b %d %H:%M}}<br>Cost: €%{{y:,.1f}}k/h<extra></extra>",
                )
            )
        _add_peak_marker(fig_cost, peak_ts_str, peak_label)
        utils.apply_plotly_style(
            fig_cost,
            title="Hourly Redispatch 2.0 Cost (Thousand €/h)",
            height=390,
            yaxis_title="Hourly Cost (k€/h)",
        )
        st.plotly_chart(fig_cost, width="stretch", theme=None)

    with col_curt:
        fig_curt = go.Figure()
        for sc in selected_scenarios:
            sub = mb_df[mb_df["scenario"] == sc]
            fig_curt.add_trace(
                go.Scatter(
                    x=sub["timestamp"],
                    y=sub["curtailed_wind_mw"],
                    name=sc,
                    mode="lines",
                    line={"color": utils.SCENARIO_COLORS[sc], "width": 2.1},
                    hovertemplate=f"<b>{sc}</b><br>%{{x|%b %d %H:%M}}<br>Curtailed: %{{y:,.1f}} MW<extra></extra>",
                )
            )
        _add_peak_marker(fig_curt, peak_ts_str, peak_label)
        utils.apply_plotly_style(
            fig_curt,
            title="Hourly Northern Wind Curtailment (MW)",
            height=390,
            yaxis_title="Curtailed Wind (MW)",
        )
        st.plotly_chart(fig_curt, width="stretch", theme=None)

    # -----------------------------------------------------------------------
    # Chart 4: 1h vs 2h Netzbooster SOC Trajectory & Opposing-End Saturation
    # -----------------------------------------------------------------------
    st.subheader("3. 1h vs 2h Netzbooster State-of-Charge (SOC) & Multi-Day Saturation Reality")
    st.info(
        f"**Why 1h/2h BESS savings cap at {winner_sav_pct:.2f}% of Scenario B (H3):** Under strict 168h energy conservation "
        f"(RTE = 85%, zero commercial arbitrage), sustained multi-day wind congestion depletes or fills "
        f"short-duration batteries. For the **{nb2_dur}h {nb2_meta['site_label']}** (`{nb2_site}`), "
        f"aggregate SOC often hovers near **50%** while one terminal unit is pinned at **100% full** "
        f"and the opposing unit is pinned at **0% empty** (**{nb2_sat}/168h** with ≥1 unit saturated)!"
    )

    nb1_df = mb_df[mb_df["scenario"] == "+Netzbooster (1h)"].sort_values("hour_idx").reset_index(drop=True)
    nb2_df = mb_df[mb_df["scenario"] == "+Netzbooster (2h)"].sort_values("hour_idx").reset_index(drop=True)

    soc_l, soc_r = st.columns(2)

    with soc_l:
        fig_nb1 = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.08,
            row_heights=[0.66, 0.34],
        )
        fig_nb1.add_trace(
            go.Scatter(
                x=nb1_df["timestamp"],
                y=nb1_df["bess_soc_pu"] * 100.0,
                name=f"{nb1_dur}h SOC (%) · {nb1_site}",
                mode="lines",
                fill="tozeroy",
                fillcolor="rgba(86, 180, 233, 0.18)",
                line={"color": utils.OKABE_ITO["blue"], "width": 2.3},
                hovertemplate="%{x|%b %d %H:%M}<br>SOC: %{y:.1f}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
        sat_1h = nb1_df[nb1_df["bess_any_unit_saturated"]]
        fig_nb1.add_trace(
            go.Scatter(
                x=sat_1h["timestamp"],
                y=sat_1h["bess_soc_pu"] * 100.0,
                name=f"Saturated Hours ({nb1_sat}/168h)",
                mode="markers",
                marker={"size": 5, "color": utils.OKABE_ITO["vermilion"]},
                hovertemplate="%{x|%b %d %H:%M}<br>Saturated SOC: %{y:.1f}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig_nb1.add_trace(
            go.Bar(
                x=nb1_df["timestamp"],
                y=nb1_df["bess_charge_mw"],
                name="Charge (+MW)",
                marker_color=utils.OKABE_ITO["green"],
                hovertemplate="%{x|%b %d %H:%M}<br>Charge: +%{y:.1f} MW<extra></extra>",
            ),
            row=2,
            col=1,
        )
        fig_nb1.add_trace(
            go.Bar(
                x=nb1_df["timestamp"],
                y=-nb1_df["bess_discharge_mw"],
                name="Discharge (-MW)",
                marker_color=utils.OKABE_ITO["amber"],
                hovertemplate="%{x|%b %d %H:%M}<br>Discharge: %{y:.1f} MW<extra></extra>",
            ),
            row=2,
            col=1,
        )
        utils.apply_plotly_style(
            fig_nb1,
            title=f"{nb1_dur}h Best · {nb1_buses} ({nb1_p:,.0f} MW / {nb1_e:,.0f} MWh)",
            height=480,
        )
        fig_nb1.update_layout(barmode="relative", margin={"t": 122})
        fig_nb1.update_yaxes(title_text="SOC (%)", range=[-3, 106], row=1, col=1)
        fig_nb1.update_yaxes(title_text="MW", range=[-nb1_p * 1.1, nb1_p * 1.1], row=2, col=1)
        st.plotly_chart(fig_nb1, width="stretch", theme=None)

    with soc_r:
        fig_nb2 = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.08,
            row_heights=[0.66, 0.34],
        )
        # Shaded per-unit envelope: min_unit_soc_pu .. max_unit_soc_pu
        fig_nb2.add_trace(
            go.Scatter(
                x=nb2_df["timestamp"],
                y=nb2_df["bess_min_unit_soc_pu"] * 100.0,
                name=f"Min Unit SOC ({nb2_empty}h empty)",
                mode="lines",
                line={"color": utils.OKABE_ITO["amber"], "width": 1.3, "dash": "dash"},
                hovertemplate="%{x|%b %d %H:%M}<br>Min Unit SOC: %{y:.1f}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig_nb2.add_trace(
            go.Scatter(
                x=nb2_df["timestamp"],
                y=nb2_df["bess_max_unit_soc_pu"] * 100.0,
                name=f"Max Unit SOC ({nb2_full}h full)",
                mode="lines",
                fill="tonexty",
                fillcolor="rgba(0, 158, 115, 0.14)",
                line={"color": utils.OKABE_ITO["purple"], "width": 1.3, "dash": "dash"},
                hovertemplate="%{x|%b %d %H:%M}<br>Max Unit SOC: %{y:.1f}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig_nb2.add_trace(
            go.Scatter(
                x=nb2_df["timestamp"],
                y=nb2_df["bess_soc_pu"] * 100.0,
                name="Aggregate SOC (%)",
                mode="lines",
                line={"color": utils.OKABE_ITO["green"], "width": 2.5},
                hovertemplate="%{x|%b %d %H:%M}<br>Aggregate SOC: %{y:.1f}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig_nb2.add_trace(
            go.Bar(
                x=nb2_df["timestamp"],
                y=nb2_df["bess_charge_mw"],
                name="Charge (+MW)",
                marker_color=utils.OKABE_ITO["green"],
                hovertemplate="%{x|%b %d %H:%M}<br>Charge: +%{y:.1f} MW<extra></extra>",
            ),
            row=2,
            col=1,
        )
        fig_nb2.add_trace(
            go.Bar(
                x=nb2_df["timestamp"],
                y=-nb2_df["bess_discharge_mw"],
                name="Discharge (-MW)",
                marker_color=utils.OKABE_ITO["amber"],
                hovertemplate="%{x|%b %d %H:%M}<br>Discharge: %{y:.1f} MW<extra></extra>",
            ),
            row=2,
            col=1,
        )
        utils.apply_plotly_style(
            fig_nb2,
            title=f"{nb2_dur}h Winner: {nb2_site} ({nb2_p:,.0f} MW / {nb2_e:,.0f} MWh · Unit Envelope)",
            height=480,
        )
        fig_nb2.update_layout(barmode="relative", margin={"t": 122})
        fig_nb2.update_yaxes(title_text="SOC (%)", range=[-3, 106], row=1, col=1)
        fig_nb2.update_yaxes(title_text="MW", range=[-nb2_p * 1.1, nb2_p * 1.1], row=2, col=1)
        st.plotly_chart(fig_nb2, width="stretch", theme=None)

    # -----------------------------------------------------------------------
    # Expandable Raw Hourly Ledger
    # -----------------------------------------------------------------------
    with st.expander(
        f"Inspect Hourly Mode B Ledger ({len(mb_df):,} rows across {mb_df['scenario'].nunique()} scenarios)"
    ):
        scenario_filter = st.selectbox("Filter Scenario", utils.MODE_B_SCENARIO_ORDER, index=4)
        sub_tbl = mb_df[mb_df["scenario"] == scenario_filter].copy()
        st.dataframe(sub_tbl, width="stretch", hide_index=True)

    utils.render_footer()


if __name__ == "__main__":
    main()
