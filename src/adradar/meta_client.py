"""Meta Marketing API adapter.

Pulls ad-level daily insights and the campaign / ad set / ad hierarchy and
returns them in the same DataFrame shape as the synthetic generator, so the
rest of the pipeline does not care where data came from.

Requires `pip install facebook-business` and two environment variables:
META_ACCESS_TOKEN (with ads_read) and META_AD_ACCOUNT_ID (act_XXXXXXXX).
"""

from __future__ import annotations

from datetime import date

import pandas as pd

INSIGHT_FIELDS = [
    "ad_id", "impressions", "reach", "clicks", "spend", "actions", "action_values",
]


def _action_value(items: list[dict] | None, action_type: str = "purchase") -> float:
    """Meta reports conversions as a list of {action_type, value} dicts."""
    for item in items or []:
        if item.get("action_type") in (action_type, f"offsite_conversion.fb_pixel_{action_type}"):
            return float(item.get("value", 0))
    return 0.0


def fetch(account_id: str, token: str, since: date, until: date) -> dict[str, pd.DataFrame]:
    try:
        from facebook_business.adobjects.adaccount import AdAccount
        from facebook_business.api import FacebookAdsApi
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Install the Meta SDK first: pip install facebook-business") from exc

    FacebookAdsApi.init(access_token=token)
    account = AdAccount(account_id)

    campaigns = pd.DataFrame([
        dict(campaign_id=c["id"], name=c["name"], objective=c.get("objective", ""),
             daily_budget=float(c.get("daily_budget", 0)) / 100, status=c.get("status", ""))
        for c in account.get_campaigns(fields=["id", "name", "objective", "daily_budget", "status"])
    ])
    adsets = pd.DataFrame([
        dict(adset_id=s["id"], campaign_id=s["campaign_id"], name=s["name"], audience=s["name"])
        for s in account.get_ad_sets(fields=["id", "campaign_id", "name"])
    ])
    ads = pd.DataFrame([
        dict(ad_id=a["id"], adset_id=a["adset_id"], name=a["name"],
             creative_type=a.get("creative", {}).get("object_type", "UNKNOWN"))
        for a in account.get_ads(fields=["id", "adset_id", "name", "creative{object_type}"])
    ])

    insights = account.get_insights(
        fields=INSIGHT_FIELDS,
        params={
            "level": "ad",
            "time_increment": 1,  # one row per ad per day
            "time_range": {"since": since.isoformat(), "until": until.isoformat()},
        },
    )
    rows = [
        dict(date=r["date_start"], ad_id=r["ad_id"], impressions=int(r.get("impressions", 0)),
             reach=int(r.get("reach", 0)), clicks=int(r.get("clicks", 0)), spend=float(r.get("spend", 0)),
             purchases=int(_action_value(r.get("actions"))),
             revenue=_action_value(r.get("action_values")))
        for r in insights
    ]
    return {"campaigns": campaigns, "adsets": adsets, "ads": ads, "daily_metrics": pd.DataFrame(rows)}
