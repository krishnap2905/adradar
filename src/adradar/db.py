"""SQLite storage layer. Every write is an upsert, so re-running a load is safe."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pandas as pd

from .config import ROOT, settings

SCHEMA = (ROOT / "sql" / "schema.sql").read_text()

TABLE_KEYS = {
    "campaigns": ["campaign_id"],
    "adsets": ["adset_id"],
    "ads": ["ad_id"],
    "daily_metrics": ["date", "ad_id"],
}


@contextmanager
def connect(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    path = Path(path or settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def upsert(conn: sqlite3.Connection, table: str, df: pd.DataFrame) -> int:
    """Insert rows, replacing any existing row with the same primary key."""
    if df.empty:
        return 0
    cols = list(df.columns)
    keys = TABLE_KEYS[table]
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in keys)
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
        f"ON CONFLICT({', '.join(keys)}) DO UPDATE SET {updates}"
    )
    conn.executemany(sql, df.itertuples(index=False, name=None))
    return len(df)


def query(conn: sqlite3.Connection, sql: str, params: tuple | dict = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, conn, params=params)


def save_alerts(conn: sqlite3.Connection, alerts: pd.DataFrame) -> int:
    if alerts.empty:
        return 0
    cols = ["date", "severity", "entity_type", "entity_id", "rule", "message"]
    conn.executemany(
        f"INSERT OR REPLACE INTO alerts ({', '.join(cols)}) VALUES (?,?,?,?,?,?)",
        alerts[cols].itertuples(index=False, name=None),
    )
    return len(alerts)
