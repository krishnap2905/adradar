# AdRadar — Meta Ads Anomaly Detection & Budget Optimizer

[![CI](https://github.com/YOUR_USERNAME/adradar/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_USERNAME/adradar/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## Overview

**Problem:** Meta Ads Manager reports metrics but doesn't detect problems. Cost spikes, tracking failures
and creative fatigue go unnoticed and waste budget.

**Solution:** a Python/SQL pipeline and Streamlit dashboard that ingests daily ad-level insights, detects
problems statistically, and recommends budget reallocation.

**Approach:**
- **ETL:** Meta Marketing API, or a synthetic data generator using the same schema, loads data into SQLite
  with idempotent upserts. Metrics (ROAS, CPC, CPA, CTR) are computed in SQL.
- **Anomaly detection:** weekday-adjusted rolling robust z-score (median/MAD) with a 20% minimum change.
- **Fatigue detection:** compares an ad's first-week and last-week CTR, with a rising-frequency check and a
  trend-line slope test.
- **Optimizer:** reallocates budget from campaigns below target ROAS to the best performers, with the total
  budget held constant.
- **Ops:** pytest suite (11 tests), GitHub Actions for CI and a daily refresh, Slack alerts.

**Result:** detected 3 of 3 injected incidents with no false alarms on a stable series.

---

AdRadar pulls Meta (Facebook/Instagram) ad data every day, stores it in SQL, and turns it into a
dashboard that answers the three questions a growth team asks every morning:

1. **Is anything broken?** Anomaly detection flags cost spikes, conversion drops and tracking outages.
2. **Which creatives are wearing out?** Fatigue detection finds ads whose CTR is decaying as frequency climbs.
3. **Where should the budget go?** An optimizer shifts spend from losing campaigns to the best ones.

It runs out of the box on a realistic synthetic dataset, and switches to a live ad account through the
Meta Marketing API by setting two environment variables.

![Overview](docs/overview.png)

---

## Features

| | |
|---|---|
| **KPI overview** | Spend, revenue, ROAS, purchases, CPA and CTR, each compared with the previous period |
| **Campaign analysis** | Spend vs return bubble chart, sortable table, per-campaign drill-down with anomalies marked |
| **Anomaly detection** | Weekday-adjusted, robust rolling z-score on CPC, CPM, CTR, conversion rate and ROAS |
| **Ad fatigue** | Flags creatives whose CTR fell 30%+ since launch while frequency rose, with the decay curve |
| **Budget optimizer** | Reallocates budget from campaigns below target ROAS, preserving total spend, with a revenue estimate |
| **Alerts** | Ranked critical / warning / info alerts, saved to the database and posted to Slack |
| **Automation** | GitHub Actions runs the pipeline daily; CI runs lint and tests on every push |

| Alerts | Ad fatigue | Budget optimizer |
|---|---|---|
| ![Alerts](docs/alerts.png) | ![Fatigue](docs/fatigue.png) | ![Budget](docs/budget.png) |

---

## How it works

```mermaid
flowchart LR
    A[Meta Marketing API] -->|insights, ad level, daily| C
    B[Synthetic data engine] -->|same schema| C
    C[Pipeline: extract + upsert] --> D[(SQLite)]
    D --> E[Analytics: SQL aggregates]
    E --> F[Anomaly detection]
    E --> G[Fatigue detection]
    E --> H[Budget optimizer]
    F & G & H --> I[Alerts]
    I --> J[Slack digest]
    D --> K[Streamlit dashboard]
```

**Data model.** Tables mirror Meta's hierarchy: `campaigns → adsets → ads → daily_metrics`, with a
`v_ad_daily` view joining them. `daily_metrics` has a composite primary key `(date, ad_id)` and every
load is an upsert, so re-running the pipeline never double-counts. All derived metrics (ROAS, CPC, CTR,
CPM, CPA, conversion rate) are computed in SQL from summed totals, never by averaging ratios.

**Anomaly detection** ([`analytics.py`](src/adradar/analytics.py)):
1. Divide out the day-of-week pattern, because weekend CPMs are naturally higher and should not alert.
2. Compare each day with the **median** of the previous 21 days, scaled by the **median absolute
   deviation**. Unlike mean/standard deviation, these are not distorted by the outliers being hunted.
3. Exclude the current day from its own baseline.
4. Require both statistical significance (|z| ≥ 3) and practical significance (≥ 20% change).

**Fatigue detection** compares each ad's first and last 7 active days. An ad is flagged only when CTR has
fallen past the threshold, frequency has risen, *and* a fitted trend line slopes down, so one bad day
cannot trigger it.

**Budget optimizer** cuts a share of budget from campaigns below target ROAS and spreads it across
campaigns with ROAS ≥ 2 in proportion to their return, capped per campaign. Total budget is preserved.
The revenue estimate assumes ROAS holds at the new budget, so the app labels it an upper bound.

**Synthetic data engine** ([`generator.py`](src/adradar/generator.py)) models six campaigns across the
funnel with budget pacing, weekend effects, per-creative quality, ad fatigue that grows with
cumulative frequency, and three injected incidents for the detectors to find: an auction spike (CPM +80%),
a pixel/tracking outage (purchases near zero) and a viral creative (CTR ×3). The tests check that all
of them are caught.

---

## Quick start

```bash
git clone https://github.com/YOUR_USERNAME/adradar.git
cd adradar
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

adradar run                       # generate 90 days of sample data, detect issues, print alerts
streamlit run app/dashboard.py    # open the dashboard at http://localhost:8501
```

Example output:

```
Loaded 2,276 rows (2026-09-04 to 2026-12-02), 21 alerts raised.

Last 7 days (2026-11-26 to 2026-12-02)
  Spend 16,201 | Revenue 27,907 | ROAS 1.72x | CPC 0.93 | CPA 38.57

  [CRITICAL] 2026-12-02  Retargeting | Cart Abandoners: ROAS down 100% vs 3-week baseline (z = -4.9)
  [CRITICAL] 2026-12-01  Prospecting | Broad: CPM up 81% vs 3-week baseline (z = +34.7)
  [WARNING ] 2026-12-02  Reel v3 | Add-to-cart 14d (Retargeting): CTR down 72% since launch ...
```

## Connect a real ad account

1. Create an app at [developers.facebook.com](https://developers.facebook.com) and add the **Marketing API** product.
2. Generate a token with the `ads_read` permission (use a long-lived or system-user token for automation).
3. Copy `.env.example` to `.env` and fill in `META_ACCESS_TOKEN` and `META_AD_ACCOUNT_ID` (`act_…`).
4. Install the SDK and run against the live account:

```bash
pip install -e ".[meta]"
adradar run --source meta --days 30
```

For the daily GitHub Actions job, add the same values as repository secrets
(`META_ACCESS_TOKEN`, `META_AD_ACCOUNT_ID`, optionally `SLACK_WEBHOOK_URL`). Never commit tokens.

---

## Project structure

```
adradar/
├── app/dashboard.py          Streamlit UI (5 tabs, live-adjustable alert rules)
├── src/adradar/
│   ├── generator.py          synthetic Meta Ads data engine
│   ├── meta_client.py        Meta Marketing API adapter (same output schema)
│   ├── db.py                 SQLite connection, idempotent upserts
│   ├── analytics.py          KPIs, anomalies, fatigue, budget optimizer
│   ├── alerts.py             alert rules and Slack digest
│   ├── pipeline.py           extract → load → analyse → alert
│   └── cli.py                `adradar run` / `adradar report`
├── sql/schema.sql            tables, keys, index and reporting view
├── tests/                    pytest suite (11 tests)
└── .github/workflows/        CI and daily scheduled refresh
```

## Testing

```bash
pytest -q          # 11 passed
ruff check .
```

The suite covers data consistency (clicks ≤ impressions, purchases ≤ clicks), referential integrity,
idempotent loads, KPI correctness against raw totals, detection of every injected incident, no false
alarms on a steady series, and budget conservation.

## Tech stack

Python · pandas · NumPy · SQLite / SQL · Streamlit · Plotly · Meta Marketing API (`facebook-business`) ·
pytest · Ruff · GitHub Actions

## Roadmap

- Join ad data with Shopify orders through UTM tags for first-party revenue attribution
- Diminishing-returns curves per campaign so budget estimates account for saturation
- PostgreSQL backend and a hosted deployment with scheduled refresh
- Creative-level text and image features to explain why some ads fatigue faster

## License

MIT
