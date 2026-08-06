"""Grid-Aware EV Charging — single simple Streamlit app (hackathon)."""

from __future__ import annotations

import plotly.express as px
import streamlit as st

from src.billing import generate_invoices, invoices_df, live_cost_snapshot
from src.ml_models import annotate_board_with_eta, ensure_models, forecast_site_demand, model_metrics
from src.optimizer import (
    allocate_power,
    current_tariff_usd_per_kwh,
    get_site_power_cap,
    set_site_power_cap,
)
from src.seed import reset_demo, seed_if_empty
from src.sessions import (
    chargers_df,
    free_chargers_df,
    idle_vehicles_df,
    meter_series,
    session_board,
    site_power_snapshot,
    tenants_df,
    vehicles_df,
)
from src.simulator import plug_in, remote_stop, tick

st.set_page_config(page_title="Grid-Aware EV Charging", page_icon="⚡", layout="wide")

seed_if_empty()
ensure_models()

st.title("Grid-Aware EV Charging")
st.caption(
    "No real car needed — a Python simulator pretends vehicles plug in. "
    "Pipeline: Plug-in (sim) → Optimize under site kW cap → Advance time → Bill tenants"
)

# --- Sidebar controls ---
with st.sidebar:
    st.header("Controls")
    minutes = st.slider("Simulate minutes", 1, 60, 10)
    if st.button("1) Optimize power", width='stretch', type="primary"):
        results = allocate_power()
        st.success(f"Allocated {len(results)} sessions")
    if st.button("2) Advance time", width='stretch'):
        result = tick(float(minutes))
        st.info(
            f"Load {result['site_load_kw']:.0f} kW · "
            f"completed {result['completed']}"
        )
        st.rerun()
    if st.button("Run full demo cycle", width='stretch'):
        allocate_power()
        result = tick(float(minutes))
        generate_invoices()
        st.success(
            f"Optimized + simulated {minutes} min · "
            f"load {result['site_load_kw']:.0f} kW · invoices refreshed"
        )
        st.rerun()
    st.divider()
    cap = st.slider("Site power cap (kW)", 40, 300, int(get_site_power_cap()), 10)
    if st.button("Save cap", width='stretch'):
        set_site_power_cap(float(cap))
        allocate_power()
        st.rerun()
    st.divider()
    if st.button("Reset demo data", width='stretch'):
        reset_demo()
        st.rerun()

# --- Metrics ---
board = annotate_board_with_eta(session_board(active_only=True))
site = site_power_snapshot()
cap_now = get_site_power_cap()
load = float(site["power_kw"].sum()) if not site.empty else 0.0

c1, c2, c3, c4 = st.columns(4)
c1.metric("Site cap", f"{cap_now:.0f} kW")
c2.metric("Live load", f"{load:.0f} kW", f"{load / cap_now * 100:.0f}% used")
c3.metric("Active sessions", len(board))
c4.metric("Tariff", f"${current_tariff_usd_per_kwh():.2f}/kWh")

tab_board, tab_plug, tab_fleet, tab_bill, tab_ml = st.tabs(
    ["Live Board", "Plug In", "Fleet", "Billing", "ML"]
)

with tab_board:
    st.subheader("Active charging sessions")
    if board.empty:
        st.info("No active sessions. Use **Plug In** or **Reset demo data**.")
    else:
        show = board[
            [
                "session_id",
                "charger",
                "vehicle",
                "tenant",
                "priority_tier",
                "soc_pct",
                "allocated_power_kw",
                "eta_minutes",
                "status",
            ]
        ].rename(
            columns={
                "session_id": "ID",
                "priority_tier": "Priority",
                "soc_pct": "SoC %",
                "allocated_power_kw": "kW",
                "eta_minutes": "ETA min",
                "status": "Status",
            }
        )
        st.dataframe(show, width='stretch', hide_index=True)

        stop_id = st.selectbox(
            "Stop session",
            options=["—"] + [str(i) for i in board["session_id"].tolist()],
        )
        if stop_id != "—" and st.button("Stop selected session"):
            remote_stop(int(stop_id))
            st.rerun()

    left, right = st.columns(2)
    with left:
        st.subheader("Power by tenant")
        if site.empty:
            st.write("No load yet.")
        else:
            fig = px.bar(site, x="tenant", y="power_kw", text="power_kw")
            fig.add_hline(y=cap_now, line_dash="dash", line_color="red")
            fig.update_layout(height=320, margin=dict(t=10, b=10), showlegend=False)
            st.plotly_chart(fig, width='stretch')
    with right:
        st.subheader("Recent meter power")
        meters = meter_series(150)
        if meters.empty:
            st.write("No readings yet — advance time.")
        else:
            fig2 = px.line(
                meters.sort_values("ts"),
                x="ts",
                y="power_kw",
                color="charger",
            )
            fig2.update_layout(height=320, margin=dict(t=10, b=10))
            st.plotly_chart(fig2, width='stretch')

with tab_plug:
    st.subheader("Start a charging session")
    chargers = free_chargers_df()
    vehicles = idle_vehicles_df()
    if chargers.empty or vehicles.empty:
        st.warning("Need a free charger and an idle vehicle. Stop a session or reset demo.")
    else:
        a, b = st.columns(2)
        ch_name = a.selectbox("Charger", chargers["name"].tolist())
        vh_label = b.selectbox("Vehicle", vehicles["label"].tolist())
        t1, t2, t3 = st.columns(3)
        target = t1.slider("Target SoC %", 50, 100, 90)
        start_soc = t2.slider("Start SoC %", 5, 60, 25)
        dep = t3.slider("Departure hour", 0, 23, 17)
        if st.button("Plug in & optimize", type="primary"):
            try:
                cid = int(chargers.loc[chargers["name"] == ch_name, "id"].iloc[0])
                vid = int(vehicles.loc[vehicles["label"] == vh_label, "id"].iloc[0])
                sid = plug_in(
                    cid,
                    vid,
                    target_soc=float(target),
                    departure_hour=int(dep),
                    start_soc=float(start_soc),
                )
                st.success(f"Session #{sid} started on {ch_name}")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    st.subheader("Chargers")
    st.dataframe(chargers_df(), width='stretch', hide_index=True)

with tab_fleet:
    st.subheader("Tenants")
    st.dataframe(tenants_df(), width='stretch', hide_index=True)
    st.subheader("Vehicles")
    st.dataframe(vehicles_df(), width='stretch', hide_index=True)

with tab_bill:
    st.subheader("Usage & cost")
    costs = live_cost_snapshot()
    if costs.empty:
        st.write("No usage yet — advance the simulator.")
    else:
        st.dataframe(
            costs[
                [
                    "company_name",
                    "total_kwh",
                    "est_amount_usd",
                    "tariff_usd_per_kwh",
                    "session_count",
                ]
            ].rename(
                columns={
                    "company_name": "Tenant",
                    "total_kwh": "kWh",
                    "est_amount_usd": "Est. USD",
                    "tariff_usd_per_kwh": "Tariff",
                    "session_count": "Sessions",
                }
            ),
            width='stretch',
            hide_index=True,
        )
        fig = px.bar(costs, x="company_name", y="est_amount_usd", text="est_amount_usd")
        fig.update_layout(height=300, margin=dict(t=10, b=10), showlegend=False)
        st.plotly_chart(fig, width='stretch')

    if st.button("Generate invoices", type="primary"):
        inv = generate_invoices()
        st.success(f"Created {len(inv)} invoices")
        st.rerun()

    hist = invoices_df()
    st.subheader("Invoice history")
    if hist.empty:
        st.write("None yet.")
    else:
        st.dataframe(hist, width='stretch', hide_index=True)
        st.download_button(
            "Download CSV",
            hist.to_csv(index=False),
            file_name="invoices.csv",
            mime="text/csv",
        )

with tab_ml:
    st.subheader("SoC completion ETA")
    metrics = model_metrics()
    m1, m2 = st.columns(2)
    m1.metric("ETA model MAE", f"{metrics['eta'].get('mae_minutes', 0):.1f} min")
    m2.metric("Demand model MAE", f"{metrics['demand'].get('mae_kw', 0):.1f} kW")

    if board.empty:
        st.info("No active sessions.")
    else:
        st.dataframe(
            board[["vehicle", "tenant", "soc_pct", "allocated_power_kw", "eta_minutes", "priority_tier"]],
            width='stretch',
            hide_index=True,
        )

    st.subheader("Site demand forecast (next 12h)")
    fc = forecast_site_demand(hours_ahead=12, site_cap_kw=cap_now)
    fig = px.area(fc, x="ts", y="forecast_load_kw")
    fig.add_hline(y=cap_now, line_dash="dash", line_color="red")
    fig.update_layout(height=320, margin=dict(t=10, b=10))
    st.plotly_chart(fig, width='stretch')
