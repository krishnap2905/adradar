"""Runtime configuration, read from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # optional: load a local .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    data_source: str = os.getenv("ADRADAR_SOURCE", "sample")  # "sample" | "meta"
    db_path: Path = Path(os.getenv("ADRADAR_DB", ROOT / "data" / "adradar.db"))
    currency: str = os.getenv("ADRADAR_CURRENCY", "USD")

    # Meta Marketing API (only needed when data_source == "meta")
    meta_access_token: str | None = os.getenv("META_ACCESS_TOKEN")
    meta_ad_account_id: str | None = os.getenv("META_AD_ACCOUNT_ID")  # act_XXXXXXXX

    # Alert delivery (optional)
    slack_webhook_url: str | None = os.getenv("SLACK_WEBHOOK_URL")

    # Alert thresholds
    anomaly_z: float = float(os.getenv("ADRADAR_ANOMALY_Z", "3.0"))
    min_roas: float = float(os.getenv("ADRADAR_MIN_ROAS", "1.0"))
    fatigue_ctr_drop: float = float(os.getenv("ADRADAR_FATIGUE_CTR_DROP", "0.30"))


settings = Settings()
