"""Analytics: KPIs, trends, anomaly detection, ad fatigue and budget reallocation.

Aggregations are done in SQL (close to the data); statistics that need
rolling windows are done in pandas.
"""

from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from .db import query

# Derived metrics, written once and reused in every aggregate query.
DERIVED = """
    SUM(spend)        AS spend,
    SUM(revenue)      AS revenue,
    SUM(purchases)    AS purchases,
    SUM(impressions)  AS impressions,
    SUM(clicks)       AS clicks,
    SUM(revenue) / NULLIF(SUM(spend), 0)               AS roas,
    SUM(spend)   / NULLIF(SUM(clicks), 0)              AS cpc,
    1.0 * SUM(clicks) / NULLIF(SUM(impressions), 0)    AS ctr,
    1000.0 * SUM(spend) / NULLIF(SUM(impressions), 0)  AS cpm,
    SUM(spend)   / NULLIF(SUM(purchases), 0)           AS cpa,
    1.0 * SUM(purchases) / NULLIF(SUM(clicks), 0)      AS cvr
"""


def date_bounds(conn: sqlite3.Connection) -> tuple[str, str]:
    row = conn.execute("SELECT MIN(date), MAX(date) FROM daily_metrics").fetchone()
    return row[0], row[1]


def kpis(conn: sqlite3.Connection, start: str, end: str) -> dict:
    df = query(conn, f"SELECT {DERIVED} FROM daily_metrics WHERE date BETWEEN ? AND ?", (start, end))
    return df.iloc[0].fillna(0).to_dict()


def daily_trend(conn: sqlite3.Connection, start: str, end: str, campaign_id: str | None = None) -> pd.DataFrame:
    where, params = "date BETWEEN ? AND ?", [start, end]
    if campaign_id:
        where += " AND campaign_id = ?"
        params.append(campaign_id)
    return query(conn, f"SELECT date, {DERIVED} FROM v_ad_daily WHERE {where} GROUP BY date ORDER BY date",
                 tuple(params))


def campaign_summary(conn: sqlite3.Connection, start: str, end: str) -> pd.DataFrame:
    return query(conn, f"""
        SELECT c.campaign_id, c.name AS campaign, c.objective, c.daily_budget, {DERIVED}
        FROM v_ad_daily v JOIN campaigns c USING (campaign_id)
        WHERE v.date BETWEEN ? AND ?
        GROUP BY c.campaign_id ORDER BY roas DESC
    """, (start, end))


def ad_summary(conn: sqlite3.Connection, start: str, end: str) -> pd.DataFrame:
    return query(conn, f"""
        SELECT ad_id, ad, campaign, creative_type, {DERIVED},
               1.0 * SUM(impressions) / NULLIF(SUM(reach), 0) AS frequency
        FROM v_ad_daily WHERE date BETWEEN ? AND ?
        GROUP BY ad_id ORDER BY spend DESC
    """, (start, end))


def campaign_daily(conn: sqlite3.Connection) -> pd.DataFrame:
    return query(conn, f"""
        SELECT date, campaign_id, campaign, {DERIVED}
        FROM v_ad_daily GROUP BY date, campaign_id ORDER BY campaign_id, date
    """)


def ad_daily(conn: sqlite3.Connection) -> pd.DataFrame:
    return query(conn, "SELECT * FROM v_ad_daily ORDER BY ad_id, date")


# ---------------------------------------------------------------- anomalies

ANOMALY_METRICS = {
    # metric: direction that is bad (+1 = increase is bad, -1 = decrease is bad)
    "cpc": +1,
    "cpm": +1,
    "roas": -1,
    "cvr": -1,
    "ctr": -1,  # a CTR drop is a problem; a sudden jump is flagged as an opportunity
}


def detect_anomalies(daily: pd.DataFrame, z_threshold: float = 3.0, window: int = 21,
                     min_spend: float = 50.0, min_change: float = 0.20) -> pd.DataFrame:
    """Robust, weekday-adjusted rolling z-score per campaign and metric.

    1. Remove the day-of-week pattern (weekends naturally have higher CPM),
       so normal weekly swings are not flagged.
    2. Compare each day with the median of the previous `window` days, scaled
       by the median absolute deviation (MAD). Median/MAD are not dragged
       around by the outliers we are trying to find, unlike mean/std.
    3. The current day is excluded from its own baseline.
    4. A flag needs both statistical significance (|z| >= z_threshold) and
       practical significance (the value moved by at least `min_change`),
       so a steady campaign does not alert on a 5% wobble.
    """
    out = []
    for cid, g in daily.groupby("campaign_id"):
        g = g.sort_values("date").reset_index(drop=True)
        weekday = pd.to_datetime(g["date"]).dt.weekday
        for metric, bad_dir in ANOMALY_METRICS.items():
            raw = g[metric].astype(float)
            dow_factor = raw.groupby(weekday).transform("median") / raw.median()
            series = raw / dow_factor.replace(0, np.nan)
            hist = series.shift(1).rolling(window, min_periods=10)
            median = hist.median()
            mad = series.shift(1).rolling(window, min_periods=10).apply(
                lambda x: np.median(np.abs(x - np.median(x))), raw=True)
            z = (series - median) / (1.4826 * mad).replace(0, np.nan)
            for i in np.flatnonzero((z.abs() >= z_threshold).to_numpy()):
                if g.loc[i, "spend"] < min_spend:
                    continue
                zi = float(z.iloc[i])
                expected = float(median.iloc[i] * dow_factor.iloc[i])
                change = float(raw.iloc[i]) / expected - 1 if expected else np.nan
                if not abs(change) >= min_change:
                    continue
                is_bad = np.sign(zi) == bad_dir
                if metric == "ctr" and zi > 0:
                    severity, kind = "info", "opportunity"
                elif is_bad:
                    severity, kind = ("critical" if abs(change) >= 0.5 or abs(zi) >= 2 * z_threshold
                                      else "warning"), "problem"
                else:
                    severity, kind = "info", "improvement"
                out.append(dict(date=g.loc[i, "date"], campaign_id=cid, campaign=g.loc[i, "campaign"],
                                metric=metric, value=float(raw.iloc[i]), expected=expected,
                                z=round(zi, 2), change=change,
                                severity=severity, kind=kind))
    cols = ["date", "campaign_id", "campaign", "metric", "value", "expected", "z", "change", "severity", "kind"]
    df = pd.DataFrame(out, columns=cols)
    return df.assign(abs_z=df["z"].abs()).sort_values(["date", "abs_z"], ascending=[False, False]).drop(columns="abs_z")


# ------------------------------------------------------------------ fatigue

def detect_fatigue(ad_daily_df: pd.DataFrame, ctr_drop: float = 0.25, min_days: int = 21) -> pd.DataFrame:
    """Flag ads whose CTR has fallen while frequency climbed.

    Compares each ad's first 7 active days with its last 7 days, and fits a
    trend line to daily CTR so a single bad day does not trigger the flag.
    """
    rows = []
    for ad_id, g in ad_daily_df.groupby("ad_id"):
        g = g[g["impressions"] > 0].sort_values("date")
        if len(g) < min_days:
            continue
        early, late = g.head(7), g.tail(7)
        ctr_early = early["clicks"].sum() / early["impressions"].sum()
        ctr_late = late["clicks"].sum() / late["impressions"].sum()
        freq_early = early["impressions"].sum() / early["reach"].sum()
        freq_late = late["impressions"].sum() / late["reach"].sum()
        drop = 1 - ctr_late / ctr_early if ctr_early else 0.0
        daily_ctr = (g["clicks"] / g["impressions"]).to_numpy()
        slope = float(np.polyfit(np.arange(len(daily_ctr)), daily_ctr, 1)[0])
        if drop >= ctr_drop and freq_late > freq_early and slope < 0:
            rows.append(dict(ad_id=ad_id, ad=g["ad"].iloc[0], campaign=g["campaign"].iloc[0],
                             creative_type=g["creative_type"].iloc[0], days_live=len(g),
                             ctr_first_week=ctr_early, ctr_last_week=ctr_late, ctr_drop=drop,
                             freq_first_week=freq_early, freq_last_week=freq_late,
                             spend_last_week=float(late["spend"].sum())))
    cols = ["ad_id", "ad", "campaign", "creative_type", "days_live", "ctr_first_week", "ctr_last_week",
            "ctr_drop", "freq_first_week", "freq_last_week", "spend_last_week"]
    return pd.DataFrame(rows, columns=cols).sort_values("ctr_drop", ascending=False)


# -------------------------------------------------------------- budget plan

def budget_recommendations(summary: pd.DataFrame, min_roas: float = 1.0, cut: float = 0.3,
                           max_increase: float = 0.5) -> pd.DataFrame:
    """Move budget from campaigns below `min_roas` to the strongest campaigns.

    Losers give up `cut` of their daily budget; the freed amount is split
    across campaigns with ROAS >= 2 in proportion to their ROAS, each capped
    at +`max_increase`. Total daily budget is preserved. The revenue estimate
    assumes ROAS holds at the new budget, so it is an upper bound.
    """
    df = summary[["campaign_id", "campaign", "daily_budget", "roas"]].copy()
    df["roas"] = df["roas"].fillna(0)
    df["new_budget"] = df["daily_budget"]

    losers = df["roas"] < min_roas
    pool = float((df.loc[losers, "daily_budget"] * cut).sum())
    df.loc[losers, "new_budget"] = df.loc[losers, "daily_budget"] * (1 - cut)

    winners = df.index[df["roas"] >= 2.0]
    remaining = pool
    while remaining > 0.01 and len(winners):
        weights = df.loc[winners, "roas"] / df.loc[winners, "roas"].sum()
        headroom = df.loc[winners, "daily_budget"] * (1 + max_increase) - df.loc[winners, "new_budget"]
        add = np.minimum(weights * remaining, headroom)
        if add.sum() <= 0.01:
            break
        df.loc[winners, "new_budget"] += add
        remaining -= float(add.sum())
        winners = [w for w in winners if headroom[w] - add[w] > 0.01]
    if remaining > 0.01:  # nowhere to put it: return it to the losers rather than lose it
        loser_budget = df.loc[losers, "daily_budget"]
        df.loc[losers, "new_budget"] += remaining * loser_budget / loser_budget.sum()

    df["change"] = df["new_budget"] - df["daily_budget"]
    df["est_daily_revenue_change"] = df["change"] * df["roas"]
    df["action"] = np.select([df["change"] > 0.01, df["change"] < -0.01], ["Increase", "Decrease"], "Hold")
    return df.sort_values("change", ascending=False)
