from datetime import date

import numpy as np
import pandas as pd
import pytest

from adradar import analytics, db, generator
from adradar.alerts import build_alerts

END = date(2026, 11, 30)


@pytest.fixture(scope="module")
def data():
    return generator.generate(days=90, end=END, seed=7)


@pytest.fixture()
def conn(tmp_path, data):
    with db.connect(tmp_path / "test.db") as c:
        for t in ("campaigns", "adsets", "ads", "daily_metrics"):
            db.upsert(c, t, data[t])
        yield c


# ---------------------------------------------------------------- generator

def test_generator_is_reproducible():
    a = generator.generate(days=30, end=END, seed=1)["daily_metrics"]
    b = generator.generate(days=30, end=END, seed=1)["daily_metrics"]
    pd.testing.assert_frame_equal(a, b)


def test_generator_values_are_consistent(data):
    m = data["daily_metrics"]
    assert (m["clicks"] <= m["impressions"]).all()
    assert (m["purchases"] <= m["clicks"]).all()
    assert (m["reach"] <= m["impressions"]).all()
    assert (m["spend"] > 0).all()
    assert m["date"].max() == END.isoformat()


def test_ids_link_up(data):
    assert set(data["ads"]["adset_id"]) <= set(data["adsets"]["adset_id"])
    assert set(data["adsets"]["campaign_id"]) <= set(data["campaigns"]["campaign_id"])
    assert set(data["daily_metrics"]["ad_id"]) <= set(data["ads"]["ad_id"])


# --------------------------------------------------------------------- db

def test_upsert_is_idempotent(conn, data):
    before = conn.execute("SELECT COUNT(*), SUM(spend) FROM daily_metrics").fetchone()
    db.upsert(conn, "daily_metrics", data["daily_metrics"])  # load the same rows again
    after = conn.execute("SELECT COUNT(*), SUM(spend) FROM daily_metrics").fetchone()
    assert before == after


# -------------------------------------------------------------- analytics

def test_kpis_match_raw_totals(conn, data):
    m = data["daily_metrics"]
    k = analytics.kpis(conn, m["date"].min(), m["date"].max())
    assert k["spend"] == pytest.approx(m["spend"].sum())
    assert k["roas"] == pytest.approx(m["revenue"].sum() / m["spend"].sum())


def test_campaign_ranking_reflects_the_model(conn):
    s, e = analytics.date_bounds(conn)
    summary = analytics.campaign_summary(conn, s, e).set_index("campaign")
    assert summary["roas"].idxmax() == "Retargeting | Cart Abandoners"
    assert summary["roas"].idxmin() == "Awareness | Brand Video"


def test_injected_incidents_are_detected(conn):
    an = analytics.detect_anomalies(analytics.campaign_daily(conn))
    problems = an[an["kind"] == "problem"]
    spike = problems[(problems["campaign"] == "Prospecting | Broad") & (problems["metric"] == "cpm")]
    assert not spike.empty, "auction spike (CPM +80%) should be flagged"
    assert (spike["severity"] == "critical").any()
    outage = problems[(problems["campaign"] == "Retargeting | Cart Abandoners") & (problems["date"] == END.isoformat())]
    assert {"roas", "cvr"} & set(outage["metric"]), "tracking outage should be flagged"


def test_anomaly_detector_ignores_a_flat_series():
    dates = pd.date_range("2026-01-01", periods=60).strftime("%Y-%m-%d")
    rng = np.random.default_rng(0)
    flat = pd.DataFrame({
        "date": dates, "campaign_id": "c1", "campaign": "Steady", "spend": 500.0,
        "cpc": rng.normal(1.0, 0.02, 60), "cpm": rng.normal(10, 0.2, 60), "roas": rng.normal(3, 0.05, 60),
        "cvr": rng.normal(0.03, 0.0005, 60), "ctr": rng.normal(0.01, 0.0002, 60),
    })
    assert analytics.detect_anomalies(flat).empty


def test_fatigue_flags_decaying_ads(conn):
    fat = analytics.detect_fatigue(analytics.ad_daily(conn), ctr_drop=0.30)
    assert not fat.empty
    assert (fat["ctr_last_week"] < fat["ctr_first_week"]).all()
    assert (fat["freq_last_week"] > fat["freq_first_week"]).all()


def test_budget_plan_preserves_total_and_respects_caps(conn):
    s, e = analytics.date_bounds(conn)
    plan = analytics.budget_recommendations(analytics.campaign_summary(conn, s, e), min_roas=1.0,
                                            cut=0.3, max_increase=0.5)
    assert plan["new_budget"].sum() == pytest.approx(plan["daily_budget"].sum())
    assert (plan["new_budget"] <= plan["daily_budget"] * 1.5 + 1e-6).all()
    losers = plan[plan["roas"] < 1.0]
    assert (losers["action"] == "Decrease").all()


def test_alerts_are_built_and_sorted(conn):
    s, e = analytics.date_bounds(conn)
    an = analytics.detect_anomalies(analytics.campaign_daily(conn))
    fat = analytics.detect_fatigue(analytics.ad_daily(conn))
    week = analytics.campaign_summary(conn, (pd.Timestamp(e) - pd.Timedelta(days=6)).date().isoformat(), e)
    alerts = build_alerts(an, fat, week, as_of=e)
    assert not alerts.empty
    rank = alerts["severity"].map({"critical": 0, "warning": 1, "info": 2})
    assert rank.is_monotonic_increasing
    assert db.save_alerts(conn, alerts) == len(alerts)
