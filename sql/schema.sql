-- AdRadar schema: mirrors the Meta Marketing API hierarchy
-- (campaign -> ad set -> ad) plus a daily fact table and an alert log.

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id   TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    objective     TEXT NOT NULL,
    daily_budget  REAL NOT NULL,
    status        TEXT NOT NULL DEFAULT 'ACTIVE'
);

CREATE TABLE IF NOT EXISTS adsets (
    adset_id      TEXT PRIMARY KEY,
    campaign_id   TEXT NOT NULL REFERENCES campaigns(campaign_id),
    name          TEXT NOT NULL,
    audience      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ads (
    ad_id         TEXT PRIMARY KEY,
    adset_id      TEXT NOT NULL REFERENCES adsets(adset_id),
    name          TEXT NOT NULL,
    creative_type TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    date          TEXT NOT NULL,           -- ISO yyyy-mm-dd
    ad_id         TEXT NOT NULL REFERENCES ads(ad_id),
    impressions   INTEGER NOT NULL,
    reach         INTEGER NOT NULL,
    clicks        INTEGER NOT NULL,
    spend         REAL NOT NULL,
    purchases     INTEGER NOT NULL,
    revenue       REAL NOT NULL,
    PRIMARY KEY (date, ad_id)              -- makes every load idempotent
);

CREATE INDEX IF NOT EXISTS idx_metrics_date ON daily_metrics(date);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    date          TEXT NOT NULL,
    severity      TEXT NOT NULL,           -- info | warning | critical
    entity_type   TEXT NOT NULL,           -- campaign | ad
    entity_id     TEXT NOT NULL,
    rule          TEXT NOT NULL,
    message       TEXT NOT NULL,
    UNIQUE (date, entity_id, rule)
);

-- Ad-level daily view with names and derived metrics, used by the dashboard.
CREATE VIEW IF NOT EXISTS v_ad_daily AS
SELECT
    m.date, c.campaign_id, c.name AS campaign, s.adset_id, s.name AS adset,
    a.ad_id, a.name AS ad, a.creative_type,
    m.impressions, m.reach, m.clicks, m.spend, m.purchases, m.revenue
FROM daily_metrics m
JOIN ads a       ON a.ad_id = m.ad_id
JOIN adsets s    ON s.adset_id = a.adset_id
JOIN campaigns c ON c.campaign_id = s.campaign_id;
