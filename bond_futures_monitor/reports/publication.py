"""Plan recovery from the report files and database committed to the branch."""

from __future__ import annotations

import csv
import sqlite3
from datetime import date, timedelta
from pathlib import Path


def pending_report_dates(output_dir: Path, database: Path, cutoff: str) -> list[str]:
    """Return missing weekday candidates in order, up to the last due date."""
    end = date.fromisoformat(cutoff)
    reports = {
        p.name.removesuffix("_daily_report.md")
        for p in output_dir.glob("????-??-??_daily_report.md") if p.is_file() and p.name[:10] <= cutoff
    }
    start = end
    if reports:
        # Recover every day after an outage and revisit recent gaps left by a manual run.
        first_report = date.fromisoformat(min(reports))
        last_report = date.fromisoformat(max(reports))
        start = max(first_report, min(last_report, end - timedelta(days=4)))

    csv_dates: set[str] = set()
    csv_path = output_dir / "daily_features.csv"
    if csv_path.is_file():
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            csv_dates = {row["date"] for row in csv.DictReader(handle)}
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        database_dates = {row[0] for row in conn.execute(
            """
            SELECT f.date FROM daily_features AS f
            JOIN daily_market_signals AS s ON s.date = f.date
            JOIN futures_quotes AS q ON q.date = f.date
            WHERE f.date BETWEEN ? AND ? AND q.contract IN ('TS', 'TF', 'T', 'TL')
            GROUP BY f.date HAVING COUNT(*) = 4
            """,
            (start.isoformat(), cutoff),
        )}

    complete = reports & csv_dates & database_dates
    charts = ("futures_20d", "yield_curve", "funding_20d", "macro_history")
    pending = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        key = day.isoformat()
        index = output_dir / f"{day.year}_index.md"
        if (key in complete and index.is_file()
                and f"({key}_daily_report.md)" in index.read_text(encoding="utf-8")
                and all((output_dir / "assets" / f"{key}_{chart}.svg").is_file() for chart in charts)):
            continue
        pending.append(key)
    return pending
