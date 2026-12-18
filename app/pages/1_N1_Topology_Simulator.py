"""Page 2: Mode A — Interactive N-1 Outage & Topology Simulator (Peak Wind Hour 96)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import utils  # noqa: E402

st.set_page_config(
    page_title="N-1 Topology Simulator | DE EHV Cockpit",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _build_topology_figure(
    lines_joined: pd.DataFrame,
    buses_df: pd.DataFrame,
    mode_a_buses_slice: pd.DataFrame,
    outage_id: str,
    scenario: str,
    show_assets: bool,
    zoom_north: bool,
    show_all_buses: bool,
) -> go.Figure:
    fig = go.Figure()

    # North-South regional split latitude (51.0°N from config.yaml)
    fig.add_trace(
        go.Scattergeo(
            lon=[5.6, 15.4],
            lat=[51.0, 51.0],
            mode="lines",
            line={"color": "#94A3B8", "width": 1.2, "dash": "dot"},
            name="North / South Split (51.0°N)",
            hoverinfo="skip",
        )
    )

    lines_joined = lines_joined.copy()
    lines_joined["bucket"] = [
        utils.classify_line_bucket(float(lp), bool(out))
        for lp, out in zip(lines_joined["loading_pct"], lines_joined["is_outaged"])
    ]

    # Plot line buckets in back-to-front order so hot/outaged branches stand out
    for spec in utils.loading_bucket_specs():
        bkey = spec["key"]
        sub = lines_joined[lines_joined["bucket"] == bkey]
        if sub.empty:
            continue

        # Build None-separated coordinate arrays cleanly without trailing garbage
        n = len(sub)
        lons = np.empty(n * 3, dtype=object)
        lats = np.empty(n * 3, dtype=object)
        lons[0::3] = sub["x0"].to_numpy()
        lons[1::3] = sub["x1"].to_numpy()
        lons[2::3] = None
        lats[0::3] = sub["y0"].to_numpy()
        lats[1::3] = sub["y1"].to_numpy()
        lats[2::3] = None

        fig.add_trace(
            go.Scattergeo(
                lon=lons.tolist(),
                lat=lats.tolist(),
                mode="lines",
                line={
                    "color": spec["color"],
                    "width": spec["width"],
                    "dash": spec["dash"],
                },
                opacity=spec["opacity"],
                name=f"{spec['label']} ({n})",
                hoverinfo="skip",
            )
        )

    # Midpoint hover markers for every branch so hover tooltips show exact MW & %
    mid_lon = 0.5 * (lines_joined["x0"] + lines_joined["x1"])
    mid_lat = 0.5 * (lines_joined["y0"] + lines_joined["y1"])
    hover_texts = [
        (
            f"<b>{row['line_name']}</b> ({row['v_nom']:.0f} kV · {row['corridor_type']})<br>"
            f"{row['bus0']} → {row['bus1']}<br>"
            f"Status: <b>{'TRIPPED N-1 OUTAGE' if row['is_outaged'] else ('OVERLOADED' if row['is_overloaded'] else 'Normal')}</b><br>"
            f"AC Loading: <b>{row['loading_pct']:.2f}%</b><br>"
            f"Apparent Flow: {row['s_mva']:.1f} MVA / {row['s_nom_mva']:.1f} MVA<br>"
            f"Active Flow P0: {row['p0_mw']:,.1f} MW"
        )
        for _, row in lines_joined.iterrows()
    ]
    fig.add_trace(
        go.Scattergeo(
            lon=mid_lon,
            lat=mid_lat,
            mode="markers",
            marker={"size": 8, "color": "#0F4C81", "opacity": 0.01},
            text=hover_texts,
            hovertemplate="%{text}<extra></extra>",
            showlegend=False,
            name="Branch Hover Targets",
        )
    )

    # Outaged line explicit X marker at midpoint
    out_rows = lines_joined[lines_joined["is_outaged"]]
    if not out_rows.empty:
        fig.add_trace(
            go.Scattergeo(
                lon=0.5 * (out_rows["x0"] + out_rows["x1"]),
                lat=0.5 * (out_rows["y0"] + out_rows["y1"]),
                mode="markers+text",
                marker={
                    "size": 14,
                    "color": utils.OKABE_ITO["charcoal"],
                    "symbol": "x",
                    "line": {"width": 1.5, "color": "#FFFFFF"},
                },
                text=[f"OUTAGE: {r['line_name']}" for _, r in out_rows.iterrows()],
                textposition="middle right",
                textfont={"size": 11, "color": utils.OKABE_ITO["charcoal"]},
                name="Tripped N-1 Marker",
                hovertemplate="<b>Tripped Outage: %{text}</b><extra></extra>",
            )
        )

    # Optional all-bus overlay colored by AC voltage
    if show_all_buses:
        b_merged = buses_df.merge(
            mode_a_buses_slice[["bus_name", "v_mag_pu", "v_violation"]],
            left_on="bus_id",
            right_on="bus_name",
            how="left",
        )
        fig.add_trace(
            go.Scattergeo(
                lon=b_merged["x"],
                lat=b_merged["y"],
                mode="markers",
                marker={
                    "size": 4.5,
                    "color": b_merged["v_mag_pu"],
                    "colorscale": "Viridis",
                    "cmin": 0.98,
                    "cmax": 1.13,
                    "opacity": 0.72,
                    "showscale": False,
                },
                text=[
                    f"<b>{r['bus_id']}</b> ({r['v_nom']:.0f} kV, {r['region']})<br>"
                    f"AC Voltage: {r['v_mag_pu']:.4f} p.u."
                    for _, r in b_merged.iterrows()
                ],
                hovertemplate="%{text}<extra></extra>",
                name="EHV Buses (571)",
            )
        )

    # Optional PST & Netzbooster asset markers
    if show_assets:
        pst_buses = buses_df[buses_df["is_pst_bus"]]
        if not pst_buses.empty:
            # Group collocated 380/220 kV PST buses into unique substations for clean plotting
            pst_unique = pst_buses.drop_duplicates(subset=["x", "y"])
            fig.add_trace(
                go.Scattergeo(
                    lon=pst_unique["x"],
                    lat=pst_unique["y"],
                    mode="markers",
                    marker={
                        "size": 11,
                        "color": utils.OKABE_ITO["navy"],
                        "symbol": "diamond",
                        "line": {"width": 1.5, "color": "#FFFFFF"},
                    },
                    text=[
                        f"<b>Corridor PST Substation</b> ({r['region']})<br>"
                        f"Bus: {r['bus_id']} (±15° phase shift)"
                        for _, r in pst_unique.iterrows()
                    ],
                    hovertemplate="%{text}<extra></extra>",
                    name="3 Corridor PSTs (±15°)",
                )
            )

        nb_buses = buses_df[buses_df["bus_id"].isin(["EHV Bus 259", "EHV Bus 1797"])].copy()
        if not nb_buses.empty:
            nb_buses["role"] = nb_buses["bus_id"].map(
                {
                    "EHV Bus 259": "Netzbooster Sending Wind Bus (EHV Bus 259)",
                    "EHV Bus 1797": "Netzbooster Receiving Load Bus (EHV Bus 1797)",
                }
            )
            fig.add_trace(
                go.Scattergeo(
                    lon=nb_buses["x"],
                    lat=nb_buses["y"],
                    mode="markers",
                    marker={
                        "size": 13,
                        "color": utils.OKABE_ITO["green"],
                        "symbol": "star",
                        "line": {"width": 1.3, "color": "#FFFFFF"},
                    },
                    text=[
                        f"<b>{r['role']}</b><br>"
                        f"Voltage: {r['v_nom']:.0f} kV · Region: {r['region']}<br>"
                        f"Installed Wind: {r['wind_installed_mw']:.1f} MW · Base Load: {r['base_load_mw']:.1f} MW"
                        for _, r in nb_buses.iterrows()
                    ],
                    hovertemplate="%{text}<extra></extra>",
                    name="Netzbooster Terminals (250 MW)",
                )
            )

    lat_range = [50.4, 55.2] if zoom_north else [47.1, 55.2]
    lon_range = [5.6, 15.2]
    fig.update_geos(
        scope="europe",
        resolution=110,
        projection_type="mercator",
        lataxis_range=lat_range,
        lonaxis_range=lon_range,
        showcountries=True,
        countrycolor="#CBD5E1",
        countrywidth=1.0,
        showcoastlines=True,
        coastlinecolor="#94A3B8",
        showland=True,
        landcolor="#F8FAFC",
        showocean=True,
        oceancolor="#EFF6FF",
        showlakes=True,
        lakecolor="#EFF6FF",
        bgcolor="#FFFFFF",
    )

    utils.apply_plotly_style(fig, title=None, height=620, legend_top=True)
    fig.update_layout(
        legend={"y": 1.02, "yanchor": "bottom", "x": 0.0, "xanchor": "left"},
        margin={"l": 8, "r": 8, "t": 110, "b": 8},
    )
    return fig


def main() -> None:
    utils.render_sidebar_context()
    utils.render_honesty_banner()

    st.title("Interactive N-1 Outage & Topology Simulator (Mode A)")
    st.markdown(
        "Pre-computed full **AC Power Flow** results for the peak wind hour "
        "(**Hour 96 · 2016-05-03 00:00 · 8,067 MW wind**). Trip any Top-10 critical branch "
        "and switch across **Copper-Plate → Redispatch 2.0 → +PST → +Netzbooster** to inspect "
        "instantaneous branch loading relief and cost impact."
    )

    summary_df = utils.load_mode_a_summary()
    lines_df = utils.load_mode_a_lines()
    buses_meta = utils.load_topology_buses()
    lines_meta = utils.load_topology_lines()
    mode_a_buses = utils.load_mode_a_buses()

    # Build outage dropdown choices ordered by rank
    cp_rows = (
        summary_df[summary_df["scenario"] == "Copper-Plate"]
        .sort_values("outage_rank")
        .reset_index(drop=True)
    )
    outage_ids = cp_rows["outage_id"].tolist()
    outage_labels: dict[str, str] = {}
    for _, r in cp_rows.iterrows():
        oid = str(r["outage_id"])
        rank = int(r["outage_rank"])
        if rank == 0:
            outage_labels[oid] = f"Normal (N-0) — Intact 849-Line Grid (Copper-Plate AC: {r['max_loading_pct']:.1f}%)"
        else:
            outage_labels[oid] = f"#{rank} · {oid} — Copper-Plate N-1 AC: {r['max_loading_pct']:.1f}% ({int(r['overloaded_line_count'])} ov.)"

    # -----------------------------------------------------------------------
    # Interactive Control Strip
    # -----------------------------------------------------------------------
    ctrl_1, ctrl_2 = st.columns([1.25, 1.45])
    with ctrl_1:
        selected_outage = st.selectbox(
            "Select N-0 / N-1 Outage Contingency",
            options=outage_ids,
            index=1 if len(outage_ids) > 1 else 0,
            format_func=lambda oid: outage_labels.get(oid, oid),
        )
    with ctrl_2:
        selected_scenario = st.radio(
            "One-Click Dispatch Scenario Switch",
            options=utils.MODE_A_SCENARIO_ORDER,
            index=0,
            horizontal=True,
        )

    opt_1, opt_2, opt_3 = st.columns([1, 1, 1.2])
    with opt_1:
        show_assets = st.checkbox("Show PSTs & Netzbooster terminals", value=True)
    with opt_2:
        zoom_north = st.checkbox("Zoom to Northern corridor (>50.4°N)", value=False)
    with opt_3:
        show_all_buses = st.checkbox("Overlay 571 EHV buses (AC voltage)", value=False)

    # Slice summary for selected outage
    outage_summary = summary_df[summary_df["outage_id"] == selected_outage].copy()
    order_map = {name: i for i, name in enumerate(utils.MODE_A_SCENARIO_ORDER)}
    outage_summary["_order"] = outage_summary["scenario"].map(order_map)
    outage_summary = outage_summary.sort_values("_order").drop(columns="_order").reset_index(drop=True)

    cur_row = outage_summary[outage_summary["scenario"] == selected_scenario].iloc[0]
    cp_ref = outage_summary[outage_summary["scenario"] == "Copper-Plate"].iloc[0]
    rd_ref = outage_summary[outage_summary["scenario"] == "Redispatch 2.0"].iloc[0]

    # -----------------------------------------------------------------------
    # Live KPI Delta Cards
    # -----------------------------------------------------------------------
    m1, m2, m3, m4, m5 = st.columns(5)
    with m1:
        delta_load = float(cur_row["max_loading_pct"]) - float(cp_ref["max_loading_pct"])
        st.metric(
            label="Max EHV Line Loading (%)",
            value=utils.fmt_pct(cur_row["max_loading_pct"]),
            delta=None if selected_scenario == "Copper-Plate" else f"{delta_load:+.2f} pp vs Copper-Plate",
            delta_color="inverse",
        )
    with m2:
        delta_ov = int(cur_row["overloaded_line_count"]) - int(cp_ref["overloaded_line_count"])
        st.metric(
            label="Overloaded Lines (>100%)",
            value=f"{int(cur_row['overloaded_line_count'])} / 849",
            delta=None if selected_scenario == "Copper-Plate" else f"{delta_ov:+d} lines vs Copper-Plate",
            delta_color="inverse",
        )
    with m3:
        if selected_scenario == "Copper-Plate":
            cost_delta = "Unconstrained clearing (zero redispatch)"
            cost_d_color = "off"
        elif selected_scenario == "Redispatch 2.0":
            cost_delta = "Baseline N-1 Redispatch 2.0"
            cost_d_color = "off"
        else:
            diff_cost = float(cur_row["peak_hour_cost_eur"]) - float(rd_ref["peak_hour_cost_eur"])
            cost_delta = f"{utils.fmt_eur(diff_cost)}/h vs Redispatch 2.0"
            cost_d_color = "normal" if diff_cost <= 0 else "inverse"
        st.metric(
            label="Peak-Hour Redispatch Cost (€/h)",
            value=utils.fmt_eur(cur_row["peak_hour_cost_eur"]),
            delta=cost_delta,
            delta_color=cost_d_color,
        )
    with m4:
        curt_mw = float(cur_row["curtailed_wind_mw"])
        curt_delta = None
        if selected_scenario in {"+PST", "+Netzbooster"}:
            diff_curt = curt_mw - float(rd_ref["curtailed_wind_mw"])
            curt_delta = f"{diff_curt:+,.1f} MW vs Redispatch 2.0"
        st.metric(
            label="Peak-Hour Wind Curtailed (MW)",
            value=utils.fmt_mw(curt_mw),
            delta=curt_delta,
            delta_color="inverse",
        )
    with m5:
        st.metric(
            label="AC Bus Voltage Range (p.u.)",
            value=f"{cur_row['min_vm_pu']:.3f} – {cur_row['max_vm_pu']:.3f}",
            delta=f"AC PF {'Converged' if cur_row['ac_converged'] else 'Failed'} · Max Trafo {cur_row['max_trafo_loading_pct']:.1f}%",
            delta_color="off",
        )

    # -----------------------------------------------------------------------
    # Join Lines + Geometry and Plot Map + Top-10 Branch Bar Chart
    # -----------------------------------------------------------------------
    slice_lines = lines_df[
        (lines_df["outage_id"] == selected_outage) & (lines_df["scenario"] == selected_scenario)
    ].copy()
    lines_joined = slice_lines.merge(
        lines_meta[["line_id", "x0", "y0", "x1", "y1", "v_nom", "length_km"]],
        left_on="line_name",
        right_on="line_id",
        how="left",
    )
    buses_slice = mode_a_buses[
        (mode_a_buses["outage_id"] == selected_outage) & (mode_a_buses["scenario"] == selected_scenario)
    ]

    map_col, bar_col = st.columns([1.85, 1.0])

    with map_col:
        st.markdown(
            f"**Peak Wind Hour (Hour 96) · Outage: `{selected_outage}` · Scenario: `{selected_scenario}`**"
        )
        fig_map = _build_topology_figure(
            lines_joined=lines_joined,
            buses_df=buses_meta,
            mode_a_buses_slice=buses_slice,
            outage_id=selected_outage,
            scenario=selected_scenario,
            show_assets=show_assets,
            zoom_north=zoom_north,
            show_all_buses=show_all_buses,
        )
        st.plotly_chart(fig_map, width="stretch", theme=None)

    with bar_col:
        st.markdown("**Top-10 Most Loaded EHV Lines (AC PF)**")
        top10 = (
            lines_joined[~lines_joined["is_outaged"]]
            .sort_values("loading_pct", ascending=False)
            .head(10)
            .iloc[::-1]
            .copy()
        )
        bucket_color_map = {s["key"]: s["color"] for s in utils.loading_bucket_specs()}
        bar_colors = [
            bucket_color_map[utils.classify_line_bucket(float(lp), False)]
            for lp in top10["loading_pct"]
        ]
        fig_bar = go.Figure(
            go.Bar(
                x=top10["loading_pct"],
                y=top10["line_name"],
                orientation="h",
                marker_color=bar_colors,
                text=[f"{v:.1f}%" for v in top10["loading_pct"]],
                textposition="outside",
                cliponaxis=False,
                customdata=top10[["corridor_type", "s_mva", "s_nom_mva", "p0_mw"]].to_numpy(),
                hovertemplate=(
                    "<b>%{y}</b> (%{customdata[0]})<br>"
                    "AC Loading: <b>%{x:.2f}%</b><br>"
                    "Flow: %{customdata[1]:.1f} / %{customdata[2]:.1f} MVA<br>"
                    "P0: %{customdata[3]:,.1f} MW<extra></extra>"
                ),
            )
        )
        fig_bar.add_vline(
            x=100.0,
            line_width=1.8,
            line_dash="dash",
            line_color=utils.OKABE_ITO["charcoal"],
        )
        fig_bar.add_annotation(
            x=100.0,
            y=1.03,
            yref="paper",
            text="100% Limit",
            showarrow=False,
            font={"size": 11, "color": utils.OKABE_ITO["charcoal"]},
        )
        utils.apply_plotly_style(
            fig_bar,
            title=None,
            height=530,
            legend_top=False,
            xaxis_title="AC Line Loading (%)",
        )
        fig_bar.update_layout(margin={"l": 92, "r": 36, "t": 34, "b": 44})
        fig_bar.update_xaxes(range=[0, max(130.0, float(top10["loading_pct"].max()) * 1.24)])
        st.plotly_chart(fig_bar, width="stretch", theme=None)
        st.caption(
            "Note: Under Redispatch 2.0 / +PST / +Netzbooster, Northern N-1 corridor overloads "
            "are 100% resolved in DC (<=100%); residual ~123–127% AC loading occurs on "
            "slack-adjacent lines (`EHV Line 410`/`426`) from AC active-loss pickup & Q flows (H4). "
            "Peak-hour `+Netzbooster` cost reflects hour-96 dispatch within the coupled 168h optimization."
        )

    # -----------------------------------------------------------------------
    # Instant 4-Scenario Strip for Selected Outage
    # -----------------------------------------------------------------------
    st.subheader(f"All 4 Scenarios Under Contingency: {selected_outage}")
    strip_df = pd.DataFrame(
        {
            "Scenario": outage_summary["scenario"],
            "Max AC Loading (%)": outage_summary["max_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Overloaded Lines": outage_summary["overloaded_line_count"].map(lambda x: f"{int(x)} / 849"),
            "Max Trafo Loading (%)": outage_summary["max_trafo_loading_pct"].map(lambda x: f"{x:.2f}%"),
            "Peak-Hour Redispatch Cost (€/h)": outage_summary["peak_hour_cost_eur"].map(lambda x: utils.fmt_eur(x)),
            "Peak-Hour Wind Curtailed (MW)": outage_summary["curtailed_wind_mw"].map(lambda x: f"{x:,.1f}"),
            "Voltage Range (p.u.)": [
                f"{r['min_vm_pu']:.3f} – {r['max_vm_pu']:.3f}" for _, r in outage_summary.iterrows()
            ],
            "AC Converged": outage_summary["ac_converged"].map(lambda x: "Yes" if x else "No"),
        }
    )
    st.dataframe(strip_df, width="stretch", hide_index=True)

    utils.render_footer()


if __name__ == "__main__":
    main()
