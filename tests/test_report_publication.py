from pathlib import Path

import pytest

from bond_futures_monitor.database import connect, init_db
from bond_futures_monitor.reports.publication import pending_report_dates
from bond_futures_monitor.reports.year_index import generate_year_index
from bond_futures_monitor.trading_calendar import scheduled_run_date


def published_snapshot(output: Path, database: Path, dates: list[str]) -> None:
    assets = output / "assets"
    assets.mkdir(parents=True)
    (output / "daily_features.csv").write_text("date\n" + "\n".join(dates) + "\n", encoding="utf-8")
    with connect(database) as conn:
        init_db(conn)
        for day in dates:
            (output / f"{day}_daily_report.md").touch()
            for chart in ("futures_20d", "yield_curve", "funding_20d", "macro_history"):
                (assets / f"{day}_{chart}.svg").touch()
            conn.execute("INSERT INTO daily_features (date, details_json) VALUES (?, '{}')", (day,))
            conn.execute("INSERT INTO daily_market_signals VALUES (?, 0, 'neutral', '[]', '[]', '{}')", (day,))
            conn.executemany(
                "INSERT INTO futures_quotes VALUES (?, ?, 100, 0, 100, 10, 'test')",
                [(day, contract) for contract in ("TS", "TF", "T", "TL")],
            )
    generate_year_index(output, 2026)


def test_cross_midnight_and_dropped_runs_are_recovered_in_order(tmp_path):
    output = tmp_path / "reports"
    database = tmp_path / "monitor.db"
    published_snapshot(output, database, ["2026-12-04"])
    late = scheduled_run_date("2026-12-08T00:19:15Z")
    assert pending_report_dates(output, database, late) == ["2026-12-07"]
    backup = scheduled_run_date("2026-12-08T13:31:00Z")
    assert pending_report_dates(output, database, backup) == ["2026-12-07", "2026-12-08"]
    assert pending_report_dates(output, database, "2026-12-15") == [
        "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
        "2026-12-14", "2026-12-15",
    ]


def test_backup_skips_completed_publications(tmp_path):
    output = tmp_path / "reports"
    database = tmp_path / "monitor.db"
    published_snapshot(output, database, ["2026-12-04", "2026-12-07", "2026-12-08"])
    assert pending_report_dates(output, database, "2026-12-08") == []


@pytest.mark.parametrize("missing", ["chart", "csv", "database", "index"])
def test_existing_markdown_cannot_hide_an_incomplete_publication(tmp_path, missing):
    output = tmp_path / "reports"
    database = tmp_path / "monitor.db"
    published_snapshot(output, database, ["2026-12-04", "2026-12-07", "2026-12-08"])
    if missing == "chart":
        (output / "assets" / "2026-12-07_futures_20d.svg").unlink()
    elif missing == "csv":
        (output / "daily_features.csv").write_text("date\n2026-12-04\n2026-12-08\n", encoding="utf-8")
    elif missing == "database":
        with connect(database) as conn:
            conn.execute("DELETE FROM futures_quotes WHERE date = '2026-12-07' AND contract = 'TS'")
    else:
        index = output / "2026_index.md"
        index.write_text(index.read_text(encoding="utf-8").replace("(2026-12-07_daily_report.md)", ""),
                         encoding="utf-8")
    assert pending_report_dates(output, database, "2026-12-08") == ["2026-12-07"]
