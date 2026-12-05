"""Turn analytics findings into alerts and (optionally) post them to Slack."""

from __future__ import annotations

import json
import urllib.request

import pandas as pd

ALERT_COLS = ["date", "severity", "entity_type", "entity_id", "rule", "message"]
METRIC_LABEL = {"cpc": "CPC", "cpm": "CPM", "roas": "ROAS", "cvr": "Conversion rate", "ctr": "CTR"}


def build_alerts(anomalies: pd.DataFrame, fatigue: pd.DataFrame, summary_7d: pd.DataFrame,
                 as_of: str, min_roas: float = 1.0, lookback_days: int = 3) -> pd.DataFrame:
    rows = []

    recent = anomalies[(anomalies["date"] >= _days_before(as_of, lookback_days)) & (anomalies["kind"] != "improvement")]
    for a in recent.itertuples():
        direction = "up" if a.change > 0 else "down"
        rows.append(dict(date=a.date, severity=a.severity, entity_type="campaign", entity_id=a.campaign_id,
                         rule=f"anomaly_{a.metric}",
                         message=f"{a.campaign}: {METRIC_LABEL[a.metric]} {direction} {abs(a.change):.0%} "
                                 f"vs 3-week baseline (z = {a.z:+.1f})"))

    for f in fatigue.itertuples():
        rows.append(dict(date=as_of, severity="warning", entity_type="ad", entity_id=f.ad_id, rule="ad_fatigue",
                         message=f"{f.ad} ({f.campaign}): CTR down {f.ctr_drop:.0%} since launch while frequency "
                                 f"rose to {f.freq_last_week:.1f}. Refresh the creative."))

    for c in summary_7d[summary_7d["roas"] < min_roas].itertuples():
        rows.append(dict(date=as_of, severity="critical" if c.roas < 0.5 else "warning", entity_type="campaign",
                         entity_id=c.campaign_id, rule="low_roas",
                         message=f"{c.campaign}: 7-day ROAS {c.roas:.2f}x on {c.spend:,.0f} spend, "
                                 f"below the {min_roas:.1f}x target"))

    order = {"critical": 0, "warning": 1, "info": 2}
    df = pd.DataFrame(rows, columns=ALERT_COLS)
    return df.sort_values(by=["severity", "date"], key=lambda s: s.map(order) if s.name == "severity" else s,
                          ascending=[True, False]).reset_index(drop=True)


def post_to_slack(alerts: pd.DataFrame, webhook_url: str) -> None:
    """Send a compact digest to a Slack incoming webhook."""
    if alerts.empty:
        return
    icon = {"critical": ":red_circle:", "warning": ":large_orange_circle:", "info": ":large_blue_circle:"}
    lines = [f"{icon.get(a.severity, '')} {a.message}" for a in alerts.head(15).itertuples()]
    payload = {"text": f"*AdRadar daily digest* ({len(alerts)} alerts)\n" + "\n".join(lines)}
    req = urllib.request.Request(webhook_url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10)


def _days_before(iso_date: str, n: int) -> str:
    return (pd.Timestamp(iso_date) - pd.Timedelta(days=n)).date().isoformat()
