"""Command line entry point.

    python -m adradar.cli run            # load data (sample by default), detect issues, save alerts
    python -m adradar.cli run --source meta --days 30
    python -m adradar.cli report         # print the latest KPIs and alerts
"""

from __future__ import annotations

import argparse
import dataclasses
import logging

import pandas as pd

from . import analytics, db
from .config import settings
from .pipeline import run


def _report() -> None:
    with db.connect(settings.db_path) as conn:
        start, end = analytics.date_bounds(conn)
        if not end:
            print("No data yet. Run: python -m adradar.cli run")
            return
        week_start = (pd.Timestamp(end) - pd.Timedelta(days=6)).date().isoformat()
        k = analytics.kpis(conn, week_start, end)
        alerts = db.query(conn, "SELECT * FROM alerts WHERE date >= ? ORDER BY severity, date DESC",
                          (week_start,))
    print(f"\nLast 7 days ({week_start} to {end})")
    print(f"  Spend {k['spend']:,.0f} | Revenue {k['revenue']:,.0f} | ROAS {k['roas']:.2f}x | "
          f"CPC {k['cpc']:.2f} | CPA {k['cpa']:.2f}")
    print(f"\n{len(alerts)} alerts")
    for a in alerts.itertuples():
        print(f"  [{a.severity.upper():8}] {a.date}  {a.message}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="adradar", description="Meta Ads performance pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run", help="extract, load, analyse and alert")
    p_run.add_argument("--source", choices=["sample", "meta"], default=settings.data_source)
    p_run.add_argument("--days", type=int, default=90)
    p_run.add_argument("--no-notify", action="store_true")
    sub.add_parser("report", help="print latest KPIs and alerts")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.cmd == "run":
        cfg = dataclasses.replace(settings, data_source=args.source)
        result = run(cfg, days=args.days, notify=not args.no_notify)
        print(f"Loaded {result.rows_loaded:,} rows ({result.date_range[0]} to {result.date_range[1]}), "
              f"{len(result.alerts)} alerts raised.")
        _report()
    else:
        _report()


if __name__ == "__main__":
    main()
