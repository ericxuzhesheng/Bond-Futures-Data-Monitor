"""Read-only cross-check against the Hithink Financial API."""

import argparse
import json
import math
import os
import sqlite3
from contextlib import closing
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


BASE_URL = "https://fuyao.aicubes.cn"


class CheckError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(key, endpoint, **params):
    request = Request(f"{BASE_URL}{endpoint}?{urlencode(params)}", headers={"X-api-key": key})
    try:
        with build_opener(NoRedirect).open(request, timeout=20) as response:
            payload = json.load(response)
    except HTTPError as exc:
        raise CheckError(f"{endpoint}: HTTP {exc.code}") from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise CheckError(f"{endpoint}: {type(exc).__name__}") from exc
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        raise CheckError(f"{endpoint}: invalid response envelope")
    if payload["code"] != 0:
        raise CheckError(f"{endpoint}: API code {payload['code']}")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("item"), list):
        raise CheckError(f"{endpoint}: invalid data.item")
    return data["item"]


def positive_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def summarize(args, result):
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    counts = result.get("counts", {})
    line = "Hithink cross-check: " + result["status"]
    if counts:
        line += " (" + ", ".join(f"{label}={count}" for label, count in sorted(counts.items())) + ")"
    if result.get("reason"):
        line += ". " + result["reason"]
    print(line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            summary.write(line + "\n")


def run(args, check):
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if not key:
        summarize(args, {"status": "skipped", "reason": "HITHINK_FINANCE_API_KEY is unset"})
        return 0
    try:
        rows = check(args, key)
    except CheckError as exc:
        summarize(args, {"status": "error", "reason": str(exc)})
        return 2
    counts = Counter(row["status"] for row in rows)
    passed = bool(counts["match"]) and set(counts) <= {"match", "unsupported"}
    summarize(args, {"status": "pass" if passed else "review", "counts": dict(counts), "rows": rows})
    return 0 if passed else 2


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--report", type=Path, required=True)
    return cli


VARIETIES = ("TS", "TF", "T", "TL")


def check(args, key):
    rows = []
    with closing(sqlite3.connect(args.input.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        sessions = args.dates or [db.execute("SELECT MAX(date) FROM futures_quotes").fetchone()[0]]
        for raw_date in sessions:
            if not raw_date:
                raise CheckError("No primary futures quotes")
            session = date.fromisoformat(raw_date).isoformat()
            local = dict(db.execute("SELECT contract, close_price FROM futures_quotes WHERE date = ?", (session,)))
            remote = {}
            for row in fetch(key, "/api/futures/positions/variety-daily", date=session):
                variety = row.get("variety_code")
                if variety not in VARIETIES:
                    continue
                if row.get("date") != session or variety in remote:
                    raise CheckError(f"{variety}: unexpected or duplicate Hithink date for {session}")
                remote[variety] = row.get("main_close_price")
            for variety in VARIETIES:
                row = {"symbol": variety, "date": session}
                if not positive_number(local.get(variety)):
                    rows.append({**row, "status": "missing_primary"})
                elif not positive_number(remote.get(variety)):
                    rows.append({**row, "status": "missing_secondary"})
                else:
                    delta = remote[variety] - local[variety]
                    # The database stores the variety, not the selected contract. Providers can roll differently.
                    rows.append({**row, "difference_points": round(delta, 6),
                                 "status": "match" if abs(delta) <= 0.010000001 else "review_main_contract_or_price"})
    return rows


if __name__ == "__main__":
    cli = parser()
    cli.add_argument("--dates", nargs="+")
    raise SystemExit(run(cli.parse_args(), check))
