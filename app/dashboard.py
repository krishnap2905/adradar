"""AdRadar dashboard.  Run with:  streamlit run app/dashboard.py"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adradar import analytics, db  # noqa: E402
from adradar.alerts import build_alerts  # noqa: E402
from adradar.config import settings  # noqa: E402
from adradar.pipeline import run  # noqa: E402

st.set_page_config(page_title="AdRadar | Meta Ads Performance", page_icon="📡", layout="wide")

BLUE, GREEN, RED, AMBER, GREY = "#1877F2", "#2E9E6B", "#D64545", "#E0A100", "#8A94A6"
st.markdown("""
<style>
  .block-container {padding-top: 1.6rem;}
  [data-testid="stMetricValue"] {font-size: 1.6rem;}
  .alert {border-left: 4px solid; padding: .55rem .8rem; margin-bottom: .45rem; border-radius: 4px;
          background: rgba(128,128,128,.06); font-size: .92rem;}
  .critical {border-color: #D64545;} .warning {border-color: #E0A100;} .info {border-color: #1877F2;}
  .muted {color: #8A94A6; font-size: .85rem;}
</style>""", unsafe_allow_html=True)


# ------------------------------------------------------------------ data

def ensure_data() -> None:
    if not Path(settings.db_path).exists():
        with st.spinner("First run: generating 90 days of sample ad data..."):
            run(settings, days=90, notify=False)


@st.cache_data(ttl=600)
def load(start: str, end: str, prev_start: str, prev_end: str):
    with db.connect(settings.db_path) as conn:
        return dict(
            kpi=analytics.kpis(conn, start, end),
            kpi_prev=analytics.kpis(conn, prev_start, prev_end),
            trend=analytics.daily_trend(conn, start, end),
            campaigns=analytics.campaign_summary(conn, start, end),
            ads=analytics.ad_summary(conn, start, end),
            camp_daily=analytics.campaign_daily(conn),
            ad_daily=analytics.ad_daily(conn),
        )


ensure_data()
with db.connect(settings.db_path) as _c:
    min_d, max_d = (pd.Timestamp(x).date() for x in analytics.date_bounds(_c))

# --------------------------------------------------------------- sidebar

with st.sidebar:
    st.markdown("## 📡 AdRadar")
    st.caption("Meta Ads performance monitor")
    mode = "Sample data" if settings.data_source == "sample" else "Live: Meta Marketing API"
    st.markdown(f"**Source:** {mode}")
    preset = st.radio("Period", ["Last 7 days", "Last 14 days", "Last 30 days", "All (90 days)"], index=2)
    n = {"Last 7 days": 7, "Last 14 days": 14, "Last 30 days": 30}.get(preset, (max_d - min_d).days + 1)
    end = max_d
    start = max(min_d, end - pd.Timedelta(days=n - 1))
    prev_end = start - pd.Timedelta(days=1)
    prev_start = max(min_d, prev_end - pd.Timedelta(days=n - 1))
    st.caption(f"{start:%d %b} – {end:%d %b %Y}, compared with the previous {n} days")
    st.divider()
    st.markdown("**Alert rules**")
    min_roas = st.slider("Target ROAS", 0.5, 4.0, settings.min_roas, 0.1)
    z_thr = st.slider("Anomaly sensitivity (z)", 2.0, 5.0, settings.anomaly_z, 0.5,
                      help="Lower = more sensitive. A day is flagged when it sits this many robust "
                           "standard deviations from its weekday-adjusted 3-week baseline.")
    fatigue_drop = st.slider("Fatigue: minimum CTR drop", 0.1, 0.6, settings.fatigue_ctr_drop, 0.05,
                             help="Flag a creative when its CTR has fallen by at least this share since launch.")
    st.divider()
    if st.button("↻ Refresh data", use_container_width=True):
        run(settings, days=90, notify=False)
        st.cache_data.clear()
        st.rerun()

d = load(str(start), str(end), str(prev_start), str(prev_end))
cur = settings.currency
money = (lambda v: f"${v:,.0f}") if cur == "USD" else (lambda v: f"{v:,.0f} {cur}")

# ---------------------------------------------------------------- header

st.markdown("# Meta Ads performance")
k, p = d["kpi"], d["kpi_prev"]


def delta(key, pct=True):
    if not p.get(key):
        return None
    return f"{(k[key] / p[key] - 1):+.1%}" if pct else f"{k[key] - p[key]:+.2f}"


cols = st.columns(6)
cols[0].metric("Spend", money(k["spend"]), delta("spend"), delta_color="off")
cols[1].metric("Revenue", money(k["revenue"]), delta("revenue"))
cols[2].metric("ROAS", f"{k['roas']:.2f}x", delta("roas"))
cols[3].metric("Purchases", f"{k['purchases']:,.0f}", delta("purchases"))
cols[4].metric("CPA", f"${k['cpa']:,.2f}", delta("cpa"), delta_color="inverse")
cols[5].metric("CTR", f"{k['ctr']:.2%}", delta("ctr"))

# Alerts are recomputed live so the sidebar sliders take effect immediately
anoms = analytics.detect_anomalies(d["camp_daily"], z_thr)
fatigue = analytics.detect_fatigue(d["ad_daily"], fatigue_drop)
week_start = str((pd.Timestamp(end) - pd.Timedelta(days=6)).date())
with db.connect(settings.db_path) as _c:
    summary_7d = analytics.campaign_summary(_c, week_start, str(end))
alerts = build_alerts(anoms, fatigue, summary_7d, as_of=str(end), min_roas=min_roas)
n_crit = int((alerts["severity"] == "critical").sum())
if n_crit:
    st.error(f"**{n_crit} critical alert{'s' if n_crit > 1 else ''}** need attention. See the Alerts tab.", icon="🚨")

tab_over, tab_camp, tab_ads, tab_alert, tab_budget = st.tabs(
    ["Overview", "Campaigns", "Creatives & fatigue", f"Alerts ({len(alerts)})", "Budget optimizer"])

# -------------------------------------------------------------- overview

with tab_over:
    t = d["trend"].copy()
    t["date"] = pd.to_datetime(t["date"])
    t["roas_7d"] = t["revenue"].rolling(7, min_periods=1).sum() / t["spend"].rolling(7, min_periods=1).sum()
    fig = go.Figure()
    fig.add_bar(x=t["date"], y=t["spend"], name="Spend", marker_color=GREY, opacity=0.55)
    fig.add_scatter(x=t["date"], y=t["revenue"], name="Revenue", line=dict(color=BLUE, width=2.5))
    fig.add_scatter(x=t["date"], y=t["roas_7d"], name="ROAS (7-day rolling)", yaxis="y2",
                    line=dict(color=GREEN, width=2, dash="dot"))
    fig.add_hline(y=min_roas, line=dict(color=RED, width=1, dash="dash"), yref="y2",
                  annotation_text=f"target {min_roas:.1f}x", annotation_position="top left")
    fig.update_layout(title="Daily spend, revenue and ROAS", height=420, hovermode="x unified",
                      yaxis=dict(title=f"{cur}"), yaxis2=dict(title="ROAS", overlaying="y", side="right",
                                                             showgrid=False, rangemode="tozero"),
                      legend=dict(orientation="h", y=-0.15), margin=dict(t=50, b=10))
    st.plotly_chart(fig, use_container_width=True)

    c1, c2 = st.columns([3, 2])
    with c1:
        cs = d["campaigns"].sort_values("roas")
        colors = [GREEN if r >= 2 else (AMBER if r >= min_roas else RED) for r in cs["roas"]]
        fig = go.Figure(go.Bar(x=cs["roas"], y=cs["campaign"], orientation="h", marker_color=colors,
                               text=[f"{r:.2f}x" for r in cs["roas"]], textposition="outside"))
        fig.add_vline(x=min_roas, line=dict(color=RED, dash="dash", width=1))
        fig.update_layout(title="ROAS by campaign", height=340, margin=dict(t=50, l=10, r=30),
                          xaxis_title="Return on ad spend", xaxis_range=[0, cs["roas"].max() * 1.18])
        st.plotly_chart(fig, use_container_width=True)
    with c2:
        share = d["campaigns"][["campaign", "spend"]]
        donut = go.Figure(go.Pie(labels=share["campaign"], values=share["spend"], hole=0.55,
                                 textinfo="percent", sort=True,
                                 marker=dict(colors=px.colors.qualitative.Safe)))
        donut.update_layout(title="Share of spend", height=340, margin=dict(t=50, l=10, r=10),
                            legend=dict(font=dict(size=10)))
        st.plotly_chart(donut, use_container_width=True)

# ------------------------------------------------------------- campaigns

with tab_camp:
    cs = d["campaigns"].copy()
    fig = px.scatter(cs, x="spend", y="roas", size="revenue", color="campaign", size_max=55,
                     color_discrete_sequence=px.colors.qualitative.Safe,
                     labels={"spend": f"Spend ({cur})", "roas": "ROAS"},
                     title="Where the money goes: spend vs return (bubble = revenue)")
    fig.add_hline(y=min_roas, line=dict(color=RED, dash="dash", width=1))
    fig.update_layout(height=420, legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig, use_container_width=True)
    show = cs[["campaign", "objective", "spend", "revenue", "roas", "purchases", "cpa", "cpc", "ctr", "cpm"]]
    st.dataframe(
        show, use_container_width=True, hide_index=True,
        column_config={
            "spend": st.column_config.NumberColumn("Spend", format="$%.0f"),
            "revenue": st.column_config.NumberColumn("Revenue", format="$%.0f"),
            "roas": st.column_config.ProgressColumn("ROAS", format="%.2fx", min_value=0,
                                                    max_value=float(max(cs["roas"].max(), 1))),
            "cpa": st.column_config.NumberColumn("CPA", format="$%.2f"),
            "cpc": st.column_config.NumberColumn("CPC", format="$%.2f"),
            "ctr": st.column_config.NumberColumn("CTR", format="%.4f"),
            "cpm": st.column_config.NumberColumn("CPM", format="$%.2f"),
        })
    pick = st.selectbox("Drill into a campaign", cs["campaign"])
    cid = cs.loc[cs["campaign"] == pick, "campaign_id"].iloc[0]
    cd = d["camp_daily"][d["camp_daily"]["campaign_id"] == cid].copy()
    cd["date"] = pd.to_datetime(cd["date"])
    cd = cd[(cd["date"] >= pd.Timestamp(start)) & (cd["date"] <= pd.Timestamp(end))]
    flags = anoms[(anoms["campaign_id"] == cid) & (anoms["kind"] == "problem")]
    metric = st.radio("Metric", ["roas", "cpc", "cpm", "ctr", "cvr"], horizontal=True,
                      format_func=str.upper)
    fig = px.line(cd, x="date", y=metric, title=f"{pick}: daily {metric.upper()}", markers=True)
    f = flags[flags["metric"] == metric]
    if not f.empty:
        fig.add_scatter(x=pd.to_datetime(f["date"]), y=f["value"], mode="markers", name="Anomaly",
                        marker=dict(color=RED, size=14, symbol="x"))
    fig.update_traces(line_color=BLUE, selector=dict(type="scatter", mode="lines+markers"))
    fig.update_layout(height=340)
    st.plotly_chart(fig, use_container_width=True)

# -------------------------------------------------------------- creatives

with tab_ads:
    ads = d["ads"]
    by_type = ads.groupby("creative_type", as_index=False)[["spend", "revenue", "clicks", "impressions"]].sum()
    by_type["roas"] = by_type["revenue"] / by_type["spend"]
    by_type["ctr"] = by_type["clicks"] / by_type["impressions"]
    c1, c2 = st.columns(2)
    labels = {"creative_type": "Format", "roas": "ROAS", "ctr": "CTR"}
    c1.plotly_chart(px.bar(by_type, x="creative_type", y="roas", text_auto=".2f", labels=labels,
                           title="ROAS by creative format", color_discrete_sequence=[BLUE])
                    .update_layout(height=320), use_container_width=True)
    c2.plotly_chart(px.bar(by_type, x="creative_type", y="ctr", text_auto=".2%", labels=labels,
                           title="CTR by creative format", color_discrete_sequence=[GREEN])
                    .update_layout(height=320, yaxis_tickformat=".1%"), use_container_width=True)

    st.markdown(f"### Ad fatigue: {len(fatigue)} creatives wearing out")
    st.caption("CTR in the last 7 days vs the first 7 days live, while frequency (impressions per person) rose.")
    if fatigue.empty:
        st.success("No fatigued creatives at the current threshold.")
    else:
        st.dataframe(fatigue[["ad", "campaign", "days_live", "ctr_first_week", "ctr_last_week", "ctr_drop",
                              "freq_last_week", "spend_last_week"]],
                     hide_index=True, use_container_width=True,
                     column_config={
                         "ctr_first_week": st.column_config.NumberColumn("CTR wk 1", format="%.4f"),
                         "ctr_last_week": st.column_config.NumberColumn("CTR last wk", format="%.4f"),
                         "ctr_drop": st.column_config.ProgressColumn("CTR drop", format="%.2f", min_value=0,
                                                                     max_value=1),
                         "freq_last_week": st.column_config.NumberColumn("Frequency", format="%.2f"),
                         "spend_last_week": st.column_config.NumberColumn("Spend last wk", format="$%.0f"),
                     })
        ad_pick = st.selectbox("See the decay curve", fatigue["ad"])
        g = d["ad_daily"][d["ad_daily"]["ad"] == ad_pick].copy()
        g["date"] = pd.to_datetime(g["date"])
        g["ctr"] = g["clicks"] / g["impressions"]
        g["frequency"] = g["impressions"] / g["reach"]
        fig = go.Figure()
        fig.add_scatter(x=g["date"], y=g["ctr"].rolling(3, min_periods=1).mean(), name="CTR (3-day avg)",
                        line=dict(color=BLUE, width=2.5))
        fig.add_scatter(x=g["date"], y=g["frequency"], name="Frequency", yaxis="y2",
                        line=dict(color=AMBER, width=2, dash="dot"))
        fig.update_layout(height=340, hovermode="x unified", yaxis=dict(title="CTR", tickformat=".1%"),
                          yaxis2=dict(title="Frequency", overlaying="y", side="right", showgrid=False),
                          legend=dict(orientation="h", y=-0.2), title=ad_pick)
        st.plotly_chart(fig, use_container_width=True)

# ----------------------------------------------------------------- alerts

with tab_alert:
    left, right = st.columns([3, 2])
    with left:
        st.markdown(f"### Alerts as of {end:%d %b %Y}")
        if alerts.empty:
            st.success("All clear.")
        for a in alerts.itertuples():
            st.markdown(f'<div class="alert {a.severity}"><b>{a.severity.upper()}</b> · {a.date}<br>'
                        f'{a.message}</div>', unsafe_allow_html=True)
    with right:
        st.markdown("### Anomaly timeline")
        tl = anoms[anoms["kind"] != "improvement"].copy()
        if tl.empty:
            st.info("No anomalies at this sensitivity.")
        else:
            tl["date"] = pd.to_datetime(tl["date"])
            tl["size"] = tl["z"].abs().clip(upper=12)
            fig = px.scatter(tl, x="date", y="campaign", color="severity", size="size", hover_data=["metric", "z"],
                             color_discrete_map={"critical": RED, "warning": AMBER, "info": BLUE})
            fig.update_layout(height=420, yaxis_title=None, xaxis_title=None, legend=dict(orientation="h", y=-0.15))
            st.plotly_chart(fig, use_container_width=True)
        st.markdown('<p class="muted">Detection: weekday-adjusted robust z-score (median / MAD) over a 3-week '
                    'rolling baseline, plus a 20% minimum change.</p>', unsafe_allow_html=True)

# ----------------------------------------------------------------- budget

with tab_budget:
    st.markdown("### Budget optimizer")
    st.caption("Moves daily budget out of campaigns below target ROAS into the strongest campaigns. "
               "Total budget stays the same.")
    b1, b2 = st.columns(2)
    cut = b1.slider("Cut from under-performers", 0.1, 0.8, 0.3, 0.05)
    cap = b2.slider("Max increase per winner", 0.1, 1.0, 0.5, 0.05)
    plan = analytics.budget_recommendations(d["campaigns"], min_roas=min_roas, cut=cut, max_increase=cap)
    uplift = plan["est_daily_revenue_change"].sum()
    m1, m2, m3 = st.columns(3)
    m1.metric("Budget moved / day", money(plan.loc[plan["change"] > 0, "change"].sum()))
    m2.metric("Est. revenue change / day", money(uplift), f"{uplift * 30:+,.0f} / month")
    m3.metric("Total daily budget", money(plan["new_budget"].sum()))
    fig = go.Figure()
    fig.add_bar(y=plan["campaign"], x=plan["daily_budget"], name="Current", orientation="h", marker_color=GREY)
    fig.add_bar(y=plan["campaign"], x=plan["new_budget"], name="Recommended", orientation="h",
                marker_color=[GREEN if c > 0 else (RED if c < 0 else GREY) for c in plan["change"]])
    fig.update_layout(barmode="group", height=380, xaxis_title=f"Daily budget ({cur})",
                      legend=dict(orientation="h", y=-0.2), margin=dict(l=10))
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(plan[["campaign", "roas", "daily_budget", "new_budget", "change", "action"]],
                 hide_index=True, use_container_width=True,
                 column_config={"roas": st.column_config.NumberColumn("ROAS", format="%.2fx"),
                                "daily_budget": st.column_config.NumberColumn("Current", format="$%.0f"),
                                "new_budget": st.column_config.NumberColumn("Recommended", format="$%.0f"),
                                "change": st.column_config.NumberColumn("Change", format="$%+.0f")})
    st.caption("Estimate assumes each campaign keeps its current ROAS at the new budget. In practice returns "
               "diminish as budget grows, so treat it as an upper bound and scale in steps.")

st.markdown('<p class="muted" style="text-align:center;margin-top:2rem">AdRadar · Python · SQL · Streamlit · '
            'Meta Marketing API</p>', unsafe_allow_html=True)
