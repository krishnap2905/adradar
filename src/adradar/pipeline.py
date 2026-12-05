"""End-to-end pipeline: extract -> load -> analyse -> alert."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from . import analytics, db, generator
from .alerts import build_alerts, post_to_slack
from .config import Settings, settings

log = logging.getLogger("adradar")


@dataclass
class RunResult:
    rows_loaded: int
    date_range: tuple[str, str]
    alerts: pd.DataFrame


def extract(cfg: Settings, days: int) -> dict[str, pd.DataFrame]:
    if cfg.data_source == "meta":
        from . import meta_client

        if not (cfg.meta_access_token and cfg.meta_ad_account_id):
            raise RuntimeError("Set META_ACCESS_TOKEN and META_AD_ACCOUNT_ID to use the Meta source.")
        until = date.today() - timedelta(days=1)
        return meta_client.fetch(cfg.meta_ad_account_id, cfg.meta_access_token, until - timedelta(days=days - 1), until)
    return generator.generate(days=days)


def run(cfg: Settings = settings, days: int = 90, notify: bool = True) -> RunResult:
    data = extract(cfg, days)
    with db.connect(cfg.db_path) as conn:
        for table in ("campaigns", "adsets", "ads", "daily_metrics"):
            n = db.upsert(conn, table, data[table])
            log.info("loaded %s rows into %s", n, table)

        start, end = analytics.date_bounds(conn)
        week_start = (pd.Timestamp(end) - pd.Timedelta(days=6)).date().isoformat()

        anomalies = analytics.detect_anomalies(analytics.campaign_daily(conn), cfg.anomaly_z)
        fatigue = analytics.detect_fatigue(analytics.ad_daily(conn), cfg.fatigue_ctr_drop)
        summary_7d = analytics.campaign_summary(conn, week_start, end)
        alerts = build_alerts(anomalies, fatigue, summary_7d, as_of=end, min_roas=cfg.min_roas)
        db.save_alerts(conn, alerts)

    if notify and cfg.slack_webhook_url and not alerts.empty:
        post_to_slack(alerts, cfg.slack_webhook_url)

    return RunResult(len(data["daily_metrics"]), (start, end), alerts)
