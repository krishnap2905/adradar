"""Synthetic Meta Ads data engine.

Produces realistic, reproducible campaign data in exactly the shape the
Meta Marketing API returns, so the whole pipeline can run without an ad
account. The model encodes real-world behaviour that the analytics layer
is meant to catch:

* spend follows each campaign's daily budget with day-to-day pacing noise
* CPM varies by campaign and rises at weekends / during auction spikes
* ad fatigue: CTR decays as an ad's cumulative frequency grows
* conversion rate and average order value differ by funnel stage
* injected incidents (auction spike, tracking outage, viral creative)
  give the anomaly detector something real to find
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd


@dataclass
class CampaignSpec:
    name: str
    objective: str
    daily_budget: float
    cpm: float            # base cost per 1,000 impressions
    ctr: float            # base click-through rate
    cvr: float            # click -> purchase conversion rate
    aov: float            # average order value
    fatigue: float        # CTR decay per unit of cumulative frequency
    audiences: list[str] = field(default_factory=list)


CAMPAIGNS: list[CampaignSpec] = [
    CampaignSpec("Prospecting | Broad", "OUTCOME_SALES", 600, 9.5, 0.012, 0.030, 58, 0.020,
                 ["Broad 18-45", "Interest: Fragrance"]),
    CampaignSpec("Retargeting | Cart Abandoners", "OUTCOME_SALES", 300, 14.0, 0.021, 0.055, 64, 0.045,
                 ["Add-to-cart 14d", "Site visitors 30d"]),
    CampaignSpec("Gift Sets | Seasonal", "OUTCOME_SALES", 500, 11.0, 0.015, 0.030, 82, 0.025,
                 ["Gifting intent", "Lookalike 3% buyers"]),
    CampaignSpec("Lookalike | 1% Buyers", "OUTCOME_SALES", 400, 10.5, 0.013, 0.025, 60, 0.018,
                 ["LAL 1% purchasers", "LAL 1% high AOV"]),
    CampaignSpec("Creators | Reels UGC", "OUTCOME_SALES", 350, 7.5, 0.016, 0.006, 52, 0.060,
                 ["Creator audiences", "Broad 18-30"]),
    CampaignSpec("Awareness | Brand Video", "OUTCOME_AWARENESS", 250, 4.5, 0.006, 0.004, 55, 0.010,
                 ["Broad 18-55", "Interest: Luxury"]),
]

CREATIVES = ["Image", "Video", "Carousel", "Reel"]


def _ids(prefix: str, n: int, start: int) -> list[str]:
    return [f"{prefix}{start + i}" for i in range(n)]


def generate(days: int = 90, end: date | None = None, seed: int = 42) -> dict[str, pd.DataFrame]:
    """Return campaigns, adsets, ads and daily_metrics DataFrames."""
    rng = np.random.default_rng(seed)
    end = end or (date.today() - timedelta(days=1))
    dates = [end - timedelta(days=days - 1 - i) for i in range(days)]

    campaigns, adsets, ads, rows = [], [], [], []
    ad_counter = 0

    # Incidents, placed relative to the end of the window so they are always visible
    spike_campaign = "Prospecting | Broad"
    spike_days = {dates[-3], dates[-2]}                  # auction spike: CPM up 80%
    outage_campaign = "Retargeting | Cart Abandoners"
    outage_day = dates[-1]                               # pixel outage: purchases drop to ~0
    viral_day = dates[-12]                               # one creative goes viral

    for c_idx, spec in enumerate(CAMPAIGNS):
        cid = f"23850{c_idx + 1:03d}"
        campaigns.append(dict(campaign_id=cid, name=spec.name, objective=spec.objective,
                              daily_budget=spec.daily_budget, status="ACTIVE"))
        for s_idx, audience in enumerate(spec.audiences):
            sid = f"{cid}{s_idx + 1:02d}"
            adsets.append(dict(adset_id=sid, campaign_id=cid, name=f"{audience}", audience=audience))
            n_ads = int(rng.integers(2, 4))
            for a_idx in range(n_ads):
                ad_counter += 1
                aid = f"{sid}{a_idx + 1:02d}"
                creative = CREATIVES[(c_idx + s_idx + a_idx) % len(CREATIVES)]
                ads.append(dict(ad_id=aid, adset_id=sid, name=f"{creative} v{a_idx + 1} | {audience}",
                                creative_type=creative))

                # Per-ad personality: some creatives are simply better
                quality = rng.lognormal(0, 0.25)
                # ~30% of creatives wear out fast, the rest stay evergreen
                fatigue = spec.fatigue * (1.8 if rng.random() < 0.3 else 0.15)
                share = rng.uniform(0.6, 1.4) / (len(spec.audiences) * n_ads)
                launch = int(rng.integers(0, days // 3))      # staggered launches
                cum_freq = 0.0
                is_viral = (c_idx == 2 and s_idx == 0 and a_idx == 0)

                for d_idx, d in enumerate(dates):
                    if d_idx < launch:
                        continue
                    weekend = d.weekday() >= 5
                    pacing = rng.normal(1.0, 0.08)
                    spend = max(spec.daily_budget * share * pacing * (0.9 if weekend else 1.0), 0.5)

                    cpm = spec.cpm * rng.normal(1.0, 0.07) * (1.1 if weekend else 1.0)
                    if spec.name == spike_campaign and d in spike_days:
                        cpm *= 1.8
                    impressions = int(spend / cpm * 1000)

                    daily_freq = 1.05 + 0.012 * (d_idx - launch) + rng.normal(0, 0.02)
                    reach = max(int(impressions / max(daily_freq, 1.0)), 1)
                    cum_freq += impressions / max(reach * 8, 1)   # slow-building exposure

                    ctr = spec.ctr * quality * np.exp(-fatigue * cum_freq)
                    if is_viral and d == viral_day:
                        ctr *= 3.2
                    clicks = int(rng.binomial(impressions, min(ctr, 0.5)))

                    cvr = spec.cvr * (1.15 if weekend else 1.0) * rng.normal(1.0, 0.1)
                    if spec.name == outage_campaign and d == outage_day:
                        cvr *= 0.02
                    purchases = int(rng.binomial(clicks, float(np.clip(cvr, 0, 1))))
                    revenue = float(sum(rng.lognormal(np.log(spec.aov), 0.25, purchases)))

                    rows.append(dict(date=d.isoformat(), ad_id=aid, impressions=impressions, reach=reach,
                                     clicks=clicks, spend=round(spend, 2), purchases=purchases,
                                     revenue=round(revenue, 2)))

    return {
        "campaigns": pd.DataFrame(campaigns),
        "adsets": pd.DataFrame(adsets),
        "ads": pd.DataFrame(ads),
        "daily_metrics": pd.DataFrame(rows),
    }
