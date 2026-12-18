"""Page 4: Netzbooster Siting Sensitivity & DC-vs-AC Physics Audit (H3 & H4)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import utils  # noqa: E402

st.set_page_config(
    page_title="Siting & DC-vs-AC Audit | DE EHV Cockpit",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _sample_audit_for_svg_scatter(df: pd.DataFrame) -> pd.DataFrame:
    """Keep 100% of overloaded, peak-hour, and >=75% points; use 1-in-5 systematic subsample of <75%."""
    keep_mask = (
        df["is_ac_overloaded"]
        | df["is_peak_wind_hour"]
        | (df["dc_loading_pct"] >= 75.0)
        | (df["ac_loading_pct"] >= 75.0)
    )
    high_df = df[keep_mask]
    low_df = df[~keep_mask].iloc[::5]
    return pd.concat([high_df, low_df], ignore_index=True)


def main() -> None:
    utils.render_sidebar_context()
    utils.render_honesty_banner()

    st.title("Netzbooster Siting Sensitivity & DC-vs-AC Physics Audit")
    st.markdown(
        "Evaluating **corridor siting spread** across 4 network locations × 2 battery durations (**H3**), "
        "followed by a full **168-hour DC-SCLOPF vs AC Newton-Raphson Power Flow audit** testing "
        "whether tightening the DC thermal limit to **95%** eliminates AC residual excursions (**H4**)."
    )

    siting_df = utils.load_siting_comparison().copy()
    audit_df = utils.load_dc_vs_ac_audit()
    buses_audit = utils.load_dc_vs_ac_buses()
    kpis_doc = utils.load_kpis()
    h4 = kpis_doc["h4_audit"]

    # =======================================================================
    # SECTION 1: NETZBOOSTER SITING SENSITIVITY (H3)
    # =======================================================================
    st.subheader("Part A · Netzbooster Corridor Siting Matrix (250 MW · 1h vs 2h)")

    short_site_map = {
        "dual_end": "Dual-End Virtual Line\n(Bus 259 + Bus 1797)",
        "sending_wind": "Sending-End Wind\n(Bus 259, North)",
        "receiving_load": "Receiving-End Load\n(Bus 1797, South)",
        "non_critical": "Non-Critical Control\n(Bus 1913, South)",
    }
    site_order = ["dual_end", "sending_wind", "receiving_load", "non_critical"]
    siting_df["site_short"] = siting_df["site_id"].map(short_site_map)

    winner_2h = siting_df[siting_df["is_overall_winner"]].iloc[0]
    best_1h = siting_df[(siting_df["duration_h"] == 1.0) & (siting_df["is_best_for_duration"])].iloc[0]
    best_wind = siting_df.sort_values("wind_curtailment_avoided_mwh", ascending=False).iloc[0]
    ctrl_row = siting_df[siting_df["site_id"] == "non_critical"].iloc[0]

    s1, s2, s3, s4 = st.columns(4)
    with s1:
        st.metric(
            label="Overall Winner (2h · 500 MWh)",
            value=f"€{winner_2h['savings_per_mw_eur_week']:,.0f}/MW·wk",
            delta=f"{utils.fmt_eur(winner_2h['savings_vs_b_eur'])} saved · {winner_2h['site_id']}",
            delta_color="normal",
        )
    with s2:
        st.metric(
            label="Best 1h Siting (250 MWh)",
            value=f"€{best_1h['savings_per_mw_eur_week']:,.0f}/MW·wk",
            delta=f"{utils.fmt_eur(best_1h['savings_vs_b_eur'])} saved · {best_1h['site_id']}",
            delta_color="normal",
        )
    with s3:
        st.metric(
            label="Max Wind Curtailment Relief",
            value=f"+{best_wind['wind_curtailment_avoided_mwh']:,.1f} MWh",
            delta=f"{best_wind['site_id']} ({best_wind['duration_h']:.0f}h)",
            delta_color="normal",
        )
    with s4:
        st.metric(
            label="Non-Critical Control (Bus 1913)",
            value=f"€{ctrl_row['savings_per_mw_eur_week']:,.0f}/MW·wk",
            delta=f"{ctrl_row['efc']:.2f} EFC · Zero congestion value",
            delta_color="off",
        )

    sit_l, sit_r = st.columns(2)

    with sit_l:
        fig_sit_eur = go.Figure()
        for dur, label, color in [
            (1.0, "1h (250 MW / 250 MWh)", utils.OKABE_ITO["sky"]),
            (2.0, "2h (250 MW / 500 MWh)", utils.OKABE_ITO["green"]),
        ]:
            sub = (
                siting_df[siting_df["duration_h"] == dur]
                .set_index("site_id")
                .loc[site_order]
                .reset_index()
            )
            fig_sit_eur.add_trace(
                go.Bar(
                    name=label,
                    x=sub["site_short"],
                    y=sub["savings_per_mw_eur_week"],
                    marker_color=color,
                    text=[f"€{v:,.0f}" for v in sub["savings_per_mw_eur_week"]],
                    textposition="outside",
                    customdata=sub[["savings_vs_b_eur", "efc", "saturation_share_pct"]].to_numpy(),
                    hovertemplate=(
                        "<b>%{x}</b><br>"
                        f"{label}<br>"
                        "Value: <b>€%{y:,.2f}/MW·wk</b><br>"
                        "Total Saved: €%{customdata[0]:,.0f}<br>"
                        "EFC: %{customdata[1]:.2f} · Saturated: %{customdata[2]:.1f}%<extra></extra>"
                    ),
                )
            )
        fig_sit_eur.update_layout(barmode="group")
        utils.apply_plotly_style(
            fig_sit_eur,
            title="Weekly Redispatch Savings Efficiency (€ / MW·week)",
            height=410,
            yaxis_title="Savings (€ / MW·week)",
        )
        fig_sit_eur.update_yaxes(range=[0, float(siting_df["savings_per_mw_eur_week"].max()) * 1.18])
        st.plotly_chart(fig_sit_eur, width="stretch", theme=None)

    with sit_r:
        fig_sit_wind = go.Figure()
        for dur, label, color in [
            (1.0, "1h Wind Avoided (MWh)", utils.OKABE_ITO["blue"]),
            (2.0, "2h Wind Avoided (MWh)", utils.OKABE_ITO["navy"]),
        ]:
            sub = (
                siting_df[siting_df["duration_h"] == dur]
                .set_index("site_id")
                .loc[site_order]
                .reset_index()
            )
            fig_sit_wind.add_trace(
                go.Bar(
                    name=label,
                    x=sub["site_short"],
                    y=sub["wind_curtailment_avoided_mwh"],
                    marker_color=color,
                    text=[f"{v:+,.0f}" if abs(v) > 1 else "0" for v in sub["wind_curtailment_avoided_mwh"]],
                    textposition="outside",
                    hovertemplate="<b>%{x}</b><br>" + label + ": %{y:+,.1f} MWh<extra></extra>",
                )
            )
        fig_sit_wind.add_hline(y=0.0, line_width=1.2, line_color="#475569")
        fig_sit_wind.update_layout(barmode="group")
        utils.apply_plotly_style(
            fig_sit_wind,
            title="Wind Curtailment Delta vs +PST Baseline (MWh)",
            height=410,
            yaxis_title="Wind Curtailment Avoided (MWh)",
        )
        fig_sit_wind.update_yaxes(range=[-550, float(siting_df["wind_curtailment_avoided_mwh"].max()) * 1.2])
        st.plotly_chart(fig_sit_wind, width="stretch", theme=None)

    with st.expander("Full 8-Variant Netzbooster Siting Comparison Table"):
        disp_sit = pd.DataFrame(
            {
                "Site": siting_df["site_label"],
                "Duration (h)": siting_df["duration_h"].map(lambda x: f"{x:.0f}h"),
                "Energy (MWh)": siting_df["e_nom_mwh"].map(lambda x: f"{x:,.0f}"),
                "Savings vs +PST (€)": siting_df["savings_vs_b_eur"].map(lambda x: utils.fmt_eur(x)),
                "Savings (€/MW·wk)": siting_df["savings_per_mw_eur_week"].map(lambda x: f"€{x:,.2f}"),
                "Wind Avoided (MWh)": siting_df["wind_curtailment_avoided_mwh"].map(lambda x: f"{x:+,.1f}"),
                "EFC": siting_df["efc"].map(lambda x: f"{x:.2f}"),
                "Saturated Hours": siting_df["hours_soc_saturated"].map(lambda x: f"{int(x)} / 168"),
                "Winner": siting_df["is_overall_winner"].map(lambda x: "Overall Winner" if x else ""),
            }
        )
        st.dataframe(disp_sit, width="stretch", hide_index=True)

    st.divider()

    # =======================================================================
    # SECTION 2: DC-SCLOPF VS FULL AC PHYSICS AUDIT (H4)
    # =======================================================================
    st.subheader("Part B · DC-SCLOPF vs Full AC Power Flow Physics Audit (H4)")

    aud_ctrl1, aud_ctrl2 = st.columns([1, 1.4])
    with aud_ctrl1:
        selected_audit_sc = st.radio(
            "Select Audited Dispatch Scenario",
            options=["+Netzbooster", "+PST"],
            index=0,
            horizontal=True,
        )
    with aud_ctrl2:
        selected_s_max = st.radio(
            "Bus Voltage & Scatter Highlight Margin (s_max_pu)",
            options=[1.00, 0.95],
            index=0,
            format_func=lambda v: (
                "100% Thermal Limit (s_max_pu = 1.00)"
                if np.isclose(v, 1.0)
                else "95% Tightened Margin (s_max_pu = 0.95)"
            ),
            horizontal=True,
        )

    key_100 = "netzbooster_100" if selected_audit_sc == "+Netzbooster" else "pst_100"
    key_095 = "netzbooster_095" if selected_audit_sc == "+Netzbooster" else "pst_095"
    m100 = h4[key_100]
    m095 = h4[key_095]

    st.info(
        f"**Full-Population Metrics vs Scatter Sampling:** KPI cards below report exact "
        f"**168h × 849 lines (142,632 line-hours)** full-population AC power flow statistics from "
        f"`kpis_summary.json['h4_audit']` (never averaged over filtered subsets). "
        f"Sampling rule for scatter parquet: *{kpis_doc['metadata']['dc_audit_sampling_rule']}*"
    )

    # Full-Population H4 KPI Row
    a1, a2, a3, a4, a5 = st.columns(5)
    with a1:
        st.metric(
            label="AC PF Convergence (168h)",
            value=utils.fmt_pct(m100["ac_convergence_rate_pct"], 1),
            delta=f"100% at s_max 1.00 & 0.95",
            delta_color="off",
        )
    with a2:
        ov_drop_pct = (
            (m095["ac_overloaded_line_instances"] - m100["ac_overloaded_line_instances"])
            / m100["ac_overloaded_line_instances"]
            * 100.0
        )
        st.metric(
            label="AC Overloaded Line-Hours",
            value=f"{m100['ac_overloaded_line_instances']:,} → {m095['ac_overloaded_line_instances']:,}",
            delta=f"{ov_drop_pct:.1f}% ({m100['ac_overloaded_lines_unique']} → {m095['ac_overloaded_lines_unique']} lines)",
            delta_color="inverse",
        )
    with a3:
        tr_drop_pct = (
            (m095["ac_overloaded_trafo_instances"] - m100["ac_overloaded_trafo_instances"])
            / m100["ac_overloaded_trafo_instances"]
            * 100.0
        )
        st.metric(
            label="AC Overloaded Trafo-Hours",
            value=f"{m100['ac_overloaded_trafo_instances']:,} → {m095['ac_overloaded_trafo_instances']:,}",
            delta=f"{tr_drop_pct:.1f}% reduction @ 0.95",
            delta_color="inverse",
        )
    with a4:
        st.metric(
            label="Peak AC Loading (1.00 → 0.95)",
            value=f"{m100['max_ac_line_loading_pct']:.1f}% → {m095['max_ac_line_loading_pct']:.1f}%",
            delta=f"Pop. mean (AC−DC): +{m100['mean_ac_minus_dc_pct']:.2f} → +{m095['mean_ac_minus_dc_pct']:.2f} pp",
            delta_color="off",
        )
    with a5:
        cost_premium = float(m095["total_redispatch_cost_eur"]) - float(m100["total_redispatch_cost_eur"])
        cost_prem_pct = cost_premium / float(m100["total_redispatch_cost_eur"]) * 100.0
        st.metric(
            label="95% Margin Cost Premium",
            value=f"+{utils.fmt_eur(cost_premium)}",
            delta=f"+{cost_prem_pct:.2f}% weekly redispatch cost",
            delta_color="inverse",
        )

    aud_l, aud_r = st.columns([1.15, 1.0])

    with aud_l:
        sc_sub = audit_df[audit_df["scenario"] == selected_audit_sc]
        s100_pts = _sample_audit_for_svg_scatter(sc_sub[np.isclose(sc_sub["s_max_pu"], 1.0)])
        s095_pts = _sample_audit_for_svg_scatter(sc_sub[np.isclose(sc_sub["s_max_pu"], 0.95)])

        fig_sc = go.Figure()
        # Diagonal AC == DC line
        fig_sc.add_trace(
            go.Scatter(
                x=[0, 135],
                y=[0, 135],
                mode="lines",
                name="Ideal AC = DC",
                line={"color": "#64748B", "width": 1.3, "dash": "dot"},
                hoverinfo="skip",
            )
        )
        trace_specs = [
            (
                1.00,
                s100_pts,
                "s_max_pu = 1.00 (100% DC limit)",
                utils.OKABE_ITO["vermilion"],
                "circle",
            ),
            (
                0.95,
                s095_pts,
                "s_max_pu = 0.95 (95% DC limit)",
                utils.OKABE_ITO["blue"],
                "diamond",
            ),
        ]
        # Draw dimmed background margin first, highlighted margin on top
        trace_specs.sort(key=lambda item: np.isclose(item[0], selected_s_max))
        for margin_val, pts_df, base_label, color, sym in trace_specs:
            is_highlighted = np.isclose(margin_val, selected_s_max)
            fig_sc.add_trace(
                go.Scatter(
                    x=pts_df["dc_loading_pct"],
                    y=pts_df["ac_loading_pct"],
                    mode="markers",
                    name=f"{base_label} {'[Highlighted]' if is_highlighted else '[Background]'}",
                    marker={
                        "color": color,
                        "size": 5.5 if is_highlighted else 4.0,
                        "opacity": 0.72 if is_highlighted else 0.14,
                        "symbol": sym,
                    },
                    customdata=pts_df[["line_name", "hour_idx", "corridor_type", "ac_minus_dc_pct"]].to_numpy(),
                    hovertemplate=(
                        "<b>%{customdata[0]}</b> (h%{customdata[1]} · %{customdata[2]})<br>"
                        "DC SCLOPF: %{x:.2f}%<br>"
                        "Full AC PF: <b>%{y:.2f}%</b><br>"
                        "AC − DC: %{customdata[3]:+.2f} pp<extra></extra>"
                    ),
                )
            )
        fig_sc.add_hline(y=100.0, line_width=1.6, line_dash="dash", line_color=utils.OKABE_ITO["crimson"])
        fig_sc.add_vline(x=100.0, line_width=1.3, line_dash="dash", line_color=utils.OKABE_ITO["vermilion"])
        fig_sc.add_vline(x=95.0, line_width=1.3, line_dash="dash", line_color=utils.OKABE_ITO["blue"])
        fig_sc.add_annotation(
            x=68,
            y=127,
            text="Residual AC Overload Zone (AC > 100%, DC ≤ limit)",
            showarrow=False,
            font={"size": 11, "color": utils.OKABE_ITO["crimson"]},
            bgcolor="rgba(255,255,255,0.88)",
        )
        utils.apply_plotly_style(
            fig_sc,
            title=f"DC-SCLOPF vs Full AC Line Loading ({selected_audit_sc})",
            height=450,
            xaxis_title="Linear DC-SCLOPF Loading (%)",
            yaxis_title="Full AC Power Flow Loading (%)",
        )
        fig_sc.update_xaxes(range=[0, 108])
        fig_sc.update_yaxes(range=[0, 138])
        st.plotly_chart(fig_sc, width="stretch", theme=None)
        st.caption(
            "Scatter renders 100% of AC-overloaded, peak-hour (h96), and ≥75% line-hours, "
            "plus a 1-in-5 systematic subsample (`.iloc[::5]`) of `<75%` rows from the pre-filtered "
            "audit parquet (which retains peak hour 96, every 12h full-grid snapshot, and 100% of "
            "line-hours with `max(DC, AC) >= 50%`)."
        )

    with aud_r:
        b_sub = buses_audit[
            (buses_audit["scenario"] == selected_audit_sc)
            & np.isclose(buses_audit["s_max_pu"], selected_s_max)
        ].copy()
        b_sub["group_label"] = b_sub["region"] + " · " + b_sub["v_nom"].astype(int).astype(str) + " kV"
        group_order = ["North · 380 kV", "North · 220 kV", "South · 380 kV", "South · 220 kV"]

        fig_v = go.Figure()
        for metric_col, label, color in [
            ("mean_vm_pu_168h", "168h Mean Bus Voltage (p.u.)", utils.OKABE_ITO["blue"]),
            ("max_vm_pu_168h", "168h Max Bus Voltage (p.u.)", utils.OKABE_ITO["amber"]),
        ]:
            fig_v.add_trace(
                go.Box(
                    x=b_sub["group_label"],
                    y=b_sub[metric_col],
                    name=label,
                    marker_color=color,
                    boxpoints="outliers",
                    hovertemplate="<b>%{x}</b><br>" + label + ": %{y:.4f} p.u.<extra></extra>",
                )
            )
        fig_v.add_hline(
            y=1.05,
            line_width=1.6,
            line_dash="dash",
            line_color=utils.OKABE_ITO["crimson"],
            annotation_text="1.05 p.u. Upper Band",
            annotation_position="bottom left",
            annotation_bgcolor="rgba(255,255,255,0.88)",
            annotation_font={"size": 11, "color": utils.OKABE_ITO["crimson"]},
        )
        fig_v.add_hline(
            y=0.95,
            line_width=1.6,
            line_dash="dash",
            line_color=utils.OKABE_ITO["green"],
            annotation_text="0.95 p.u. Lower Band",
            annotation_position="top right",
        )
        fig_v.update_layout(boxmode="group")
        fig_v.update_xaxes(categoryorder="array", categoryarray=group_order)
        utils.apply_plotly_style(
            fig_v,
            title=f"571-Bus AC Voltage Envelope ({selected_audit_sc}, s_max={selected_s_max:.2f})",
            height=450,
            yaxis_title="AC Bus Voltage Magnitude (p.u.)",
        )
        fig_v.update_yaxes(range=[0.935, 1.155])
        st.plotly_chart(fig_v, width="stretch", theme=None)
        cur_m = m100 if np.isclose(selected_s_max, 1.0) else m095
        st.caption(
            f"Observed AC bus voltages: [{cur_m['v_min_pu']:.4f}, {cur_m['v_max_pu']:.4f}] p.u. "
            f"({cur_m['voltage_below_095_count']} below 0.95 p.u.; {cur_m['voltage_above_105_count']:,} "
            f"bus-hours above 1.05 p.u. driven by native SimBench PV generator setpoints of 1.068–1.092 p.u.)."
        )

    utils.render_footer()


if __name__ == "__main__":
    main()
