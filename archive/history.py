"""Archived monthly-concurrency collection for the frozen cohort, not unique players.

Steam Charts publishes calendar-month averages and peaks. This collector uses
only that table, not undocumented chart endpoints. Raw pages stay ignored;
small numeric projections can be included in the existing snapshot archive.
"""
from __future__ import annotations

import argparse
import calendar
from collections import Counter, defaultdict
import csv
from datetime import date, datetime
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import random
import time
import re
from urllib.robotparser import RobotFileParser
from zipfile import ZipFile

from stat386_final_project.acquire import AcquisitionError, SteamClient, load_json, save_json, utc_now

SOURCE = "https://steamcharts.com"
OFFSETS = (1, 2, 3, 6, 12)


class MonthlyTable(HTMLParser):
    """Read text cells from the public monthly table; never execute scripts."""
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.cell = None
        self.row = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self.depth or "common-table" in attrs.get("class", "").split():
                self.depth += 1
        elif self.depth and tag == "tr":
            self.row = []
        elif self.depth and tag in {"td", "th"}:
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if self.depth and tag in {"td", "th"} and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif self.depth and tag == "tr":
            self.rows.append(self.row)
        elif self.depth and tag == "table":
            self.depth -= 1


def parse_monthly(html: str, *, as_of: date) -> list[dict]:
    """Exclude rolling/current months; reject duplicate or malformed data.

    Missing cells stay None; observed zeros are retained. Values are sampled
    concurrency, not daily unique players. Dates identify calendar months.
    """
    parser = MonthlyTable()
    parser.feed(html)
    headers = [r for r in parser.rows if r and r[0] == "Month"]
    if not any(len(r) >= 5 and r[1] == "Avg. Players" and r[4] == "Peak Players" for r in headers):
        raise AcquisitionError("Monthly table header missing or changed")
    result, seen = [], set()
    for row in parser.rows:
        if not row or row[0] in {"Month", "Last 30 Days"}:
            continue
        if not re.fullmatch(r"[A-Za-z]+ \d{4}", row[0]):
            continue
        try:
            month = datetime.strptime(row[0], "%B %Y").date()
        except ValueError as exc:
            raise AcquisitionError("Invalid historical month") from exc
        if month >= as_of.replace(day=1):
            continue
        if len(row) != 5 or month in seen:
            raise AcquisitionError("Duplicate month or changed table layout")
        seen.add(month)
        values = []
        for text in (row[1], row[4]):
            if text in {"-", "", "N/A"}:
                values.append(None)
                continue
            try:
                value = float(text.replace(",", ""))
            except ValueError as exc:
                raise AcquisitionError("Invalid concurrent-player number") from exc
            if not math.isfinite(value) or value < 0:
                raise AcquisitionError("Invalid concurrent-player number")
            values.append(value)
        avg, peak = values
        if peak is not None and (not peak.is_integer() or avg is not None and avg > peak):
            raise AcquisitionError("Average/peak concurrent-player values inconsistent")
        result.append({"month": month.isoformat(), "average_ccu": avg,
                       "peak_ccu": int(peak) if peak is not None else None})
    return sorted(result, key=lambda r: r["month"])


def add_months(day: date, months: int) -> date:
    """Calendar-month arithmetic (Jan 31 + one month is Feb 28/29)."""
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, min(day.day, calendar.monthrange(year, month0 + 1)[1]))


def post_peak(rows: list[dict], appids: list[int], *, as_of: date) -> list[dict]:
    """Compare exact calendar months after the highest observed monthly peak.

    One row per appid/offset even when no history exists. Tied peak months use
    the earliest; the tie count is retained. Ratios are concurrency ratios,
    never longitudinal retention of individual players. No interpolation.
    """
    by_id = defaultdict(dict)
    for row in rows:
        appid, month = int(row["appid"]), row["month"]
        if month in by_id[appid]:
            raise ValueError("Duplicate appid/month")
        if date.fromisoformat(month) >= as_of.replace(day=1):
            continue
        by_id[appid][month] = row
    output = []
    for appid in appids:
        series = by_id[appid]
        valid = [r for r in series.values() if r["peak_ccu"] is not None]
        maximum = max((r["peak_ccu"] for r in valid), default=None)
        ties = sorted((r for r in valid if r["peak_ccu"] == maximum), key=lambda r: r["month"])
        peak = ties[0] if ties else None
        for offset in OFFSETS:
            target = add_months(date.fromisoformat(peak["month"]), offset) if peak else None
            later = series.get(target.isoformat()) if target else None
            status = ("no_history" if not peak else "not_yet_observable" if target >= as_of.replace(day=1)
                      else "missing_month" if later is None else "observed")
            base_avg = peak["average_ccu"] if peak else None
            later_avg = later["average_ccu"] if later else None
            later_peak = later["peak_ccu"] if later else None
            output.append({"appid": appid, "months_after_peak": offset,
                "observed_peak_month": peak["month"] if peak else None,
                "peak_month_ties": len(ties), "peak_month_peak_ccu": maximum,
                "peak_month_average_ccu": base_avg,
                "target_month": target.isoformat() if target else None, "status": status,
                "target_peak_ccu": later_peak, "target_average_ccu": later_avg,
                "peak_ccu_ratio": later_peak / maximum if maximum and later_peak is not None else None,
                "average_ccu_ratio": later_avg / base_avg if base_avg and later_avg is not None else None,
                "history_first_month": min(series) if series else None,
                "history_last_month": max(series) if series else None,
                "observed_months": len(series)})
    return output


def write_csv(path: Path, rows: list[dict], fields: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else fields)
        writer.writeheader()
        writer.writerows(rows)


def collect_history(data_dir: str | Path = "data", *, offline: bool = True,
                    limit: int | None = None, seed: int = 386, as_of: date | None = None,
                    only_appids: list[int] | None = None, interval: float = 3) -> dict:
    """Collect at most one response per uncached game, then export all saved data.

    A known working game helps distinguish a broken game page from an outage.
    Results, including failures, are cached. Individual game requests are not retried automatically.
    HTTP 400/401/403/429 and a failed control check stop the run immediately.
    """
    if interval < 2:
        raise ValueError("Use at least two seconds between requests")
    root = Path(data_dir)
    with (root / "supporting/study_games.csv").open(encoding="utf-8", newline="") as stream:
        cohort = list(csv.DictReader(stream))
    appids = sorted(int(r["appid"]) for r in cohort)
    classroom_path = root / "final/games.csv"
    if classroom_path.exists():
        with classroom_path.open(encoding="utf-8", newline="") as stream:
            classroom_ids = {int(r["appid"]) for r in csv.DictReader(stream)}
    else:
        classroom_ids = set()
    order = list(appids)
    random.Random(seed).shuffle(order)
    if only_appids is not None:
        if not set(only_appids).issubset(appids):
            raise ValueError("Historical IDs must belong to the frozen study")
        order = [a for a in order if a in set(only_appids)]
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be positive")
        order = order[:limit]
    now = utc_now()
    as_of = as_of or date.fromisoformat(now[:10])
    client = SteamClient(root / "raw", offline=offline, retries=0)
    archive = ZipFile(root / "source/snapshots.zip") if (root / "source/snapshots.zip").exists() else None
    archive_entries = ({e["path"]: e for e in json.loads(archive.read("MANIFEST.json"))["entries"]} if archive else {})
    previous_path = root / "archive/player_history/coverage.json"
    previous_report = load_json(previous_path) if previous_path.exists() else {}
    previous = {a["appid"]: a for a in previous_report.get("audit", [])}
    last_online_run = previous_report.get("last_online_run")
    if last_online_run is None and previous_report.get("network_requests"):
        last_online_run = {k: previous_report.get(k) for k in
                           ("network_requests", "request_interval_seconds", "health_checks", "stop_reason")}
    saved = {}
    outcomes = {a: dict(previous.get(a, {"appid": a, "status": "not_collected"})) for a in appids}
    health_checks = []
    last_healthy = None
    failures_in_a_row = 0
    stop_reason = None

    def projection_path(appid):
        return root / "source_summaries/steamcharts" / f"{appid}.json"

    def save_outcome(appid, record):
        save_json(projection_path(appid), record)
        saved[appid] = record
        status = record.get("status", "ok")
        if status == "ok":
            status = "observed" if record["payload"]["months"] else "no_completed_months"
        outcomes[appid] = {"appid": appid, "status": status,
                           "collected_at": record["collected_at"]}

    def checkpoint():
        records = []
        for appid in appids:
            record = saved.get(appid)
            if record is None or record.get("status", "ok") != "ok":
                continue
            for month in record["payload"]["months"]:
                if month["month"] < as_of.replace(day=1).isoformat():
                    records.append({"appid": appid, **month, "source": record["url"],
                                    "collected_at": record["collected_at"]})
        destination = root / "archive/player_history"
        write_csv(destination / "monthly_ccu.csv", records,
                  ["appid", "month", "average_ccu", "peak_ccu", "source", "collected_at"])
        comparisons = post_peak(records, appids, as_of=as_of)
        write_csv(destination / "post_peak.csv", comparisons, ["appid", "months_after_peak", "status"])
        audit = [outcomes[a] for a in appids]
        # Compare coverage across quiet/popular games instead of treating the
        # available histories as though they were a random sample.
        by_year, by_reviews = {}, {}
        for game in cohort:
            appid = int(game["appid"])
            year = game["release_date"][:4] if game.get("release_date") else "unknown"
            reviews = int(game["review_total"]) if game.get("review_total") else None
            band = ("unknown" if reviews is None else "0" if reviews == 0 else
                    "1-9" if reviews < 10 else "10-99" if reviews < 100 else
                    "100-999" if reviews < 1000 else "1000+")
            for groups, key in ((by_year, year), (by_reviews, band)):
                counts = groups.setdefault(key, {"games": 0, "with_history": 0})
                counts["games"] += 1
                counts["with_history"] += outcomes[appid]["status"] == "observed"
        classroom_observed = {a for a in classroom_ids if outcomes.get(a, {}).get("status") == "observed"}
        usable = Counter(r["months_after_peak"] for r in comparisons
                         if r["appid"] in classroom_ids and r["average_ccu_ratio"] is not None)
        report = {"schema_version": 2, "source": SOURCE, "as_of": as_of.isoformat(),
                  "selected_games": len(order), "cohort_games": len(appids),
                  "attempted": sum(a["status"] != "not_collected" for a in audit),
                  "collection_complete": all(a["status"] != "not_collected" for a in audit),
                  "status_counts": dict(Counter(a["status"] for a in audit)),
                  "monthly_rows": len(records),
                  "post_peak_status_counts": dict(Counter(r["status"] for r in comparisons)),
                  "network_requests": client.requests, "request_interval_seconds": interval,
                  "health_checks": health_checks, "stop_reason": stop_reason, "audit": audit,
                  "run_mode": "offline" if offline else "online",
                  "last_online_run": ({"started_at": now, "network_requests": client.requests,
                    "request_interval_seconds": interval, "health_checks": health_checks,
                    "stop_reason": stop_reason} if client.requests else last_online_run),
                  "coverage_by_release_year": by_year, "coverage_by_review_count": by_reviews,
                  "classroom_games": len(classroom_ids), "classroom_games_with_history": len(classroom_observed),
                  "classroom_average_ratio_counts_by_offset": dict(usable),
                  "graph_resolution_check": previous_report.get("graph_resolution_check"),
                  "metric": "Sampled monthly average and peak concurrent players; not daily unique players.",
                  "peak_definition": "Earliest calendar month with the largest observed monthly peak among available completed months; not an exact all-time peak date.",
                  "limitations": ["Coverage and tracking start vary by game; missing history is not zero.",
                    "HTTP failures are unavailable measurements, not proof a game had no players.",
                    "The latest month and rolling Last 30 Days are excluded.",
                    "Ratios do not track the same individuals, and cannot establish player retention.",
                    "The peak can reflect a later update or sale rather than launch.",
                    "A recent peak right-censors future comparisons; missing completed months remain gaps."]}
        save_json(destination / "coverage.json", report)
        return report

    def check_health():
        nonlocal last_healthy, failures_in_a_row
        controls = [a for a, r in saved.items() if r.get("status", "ok") == "ok" and r["payload"]["months"]]
        if not controls:
            raise AcquisitionError("No saved working game is available for a source health check")
        control = max(controls, key=lambda a: len(saved[a]["payload"]["months"]))
        # Refresh just this public control page. The same client keeps pacing.
        client.refresh = True
        try:
            response = client.get("steamcharts_health", f"{SOURCE}/app/{control}",
                                  response_format="html", interval=interval)
            parse_monthly(response.payload["html"], as_of=as_of)
        finally:
            client.refresh = False
        health_checks.append({"appid": control, "collected_at": response.collected_at, "status": "ok"})
        last_healthy = time.monotonic()
        failures_in_a_row = 0

    try:
        # Load every saved result first. A partial run must never discard earlier
        # histories or failures simply because it has not visited their IDs yet.
        for appid in appids:
            path = projection_path(appid)
            member = path.relative_to(root).as_posix()
            record = None
            if path.exists():
                record = load_json(path)
            elif member in archive_entries:
                import hashlib
                body = archive.read(member)
                if hashlib.sha256(body).hexdigest() != archive_entries[member]["sha256"]:
                    raise AcquisitionError("Historical projection checksum mismatch")
                record = json.loads(body)
            if record is not None:
                if record["payload"]["appid"] != appid:
                    raise AcquisitionError("Historical projection app ID mismatch")
                saved[appid] = record
                status = record.get("status", "ok")
                if status == "ok":
                    status = "observed" if record["payload"]["months"] else "no_completed_months"
                outcomes[appid] = {"appid": appid, "status": status,
                                   "collected_at": record["collected_at"]}
        if offline or all(a in saved for a in order):
            return checkpoint()
        try:
            robots = client.get("history_rules", SOURCE + "/robots.txt", response_format="html", interval=interval)
        except AcquisitionError as exc:
            if exc.http_status != 404:
                raise
        else:
            rules = RobotFileParser()
            rules.parse(robots.payload["html"].splitlines())
            if not all(rules.can_fetch("STAT386-Indie-Research", f"{SOURCE}/app/{a}") for a in order):
                raise AcquisitionError("Historical source robots rules disallow collection")
        check_health()
        attempted_now = 0
        for appid in order:
            if appid in saved:
                continue
            try:
                snapshot = client.get("steamcharts", f"{SOURCE}/app/{appid}", response_format="html", interval=interval)
                if not re.search(rf"store\.steampowered\.com/app/{appid}(?:[/?\"'])", snapshot.payload["html"]):
                    raise AcquisitionError("Historical page app ID not verified")
                months = parse_monthly(snapshot.payload["html"], as_of=as_of)
                record = {"source": "steamcharts_monthly", "url": f"{SOURCE}/app/{appid}",
                          "params": {}, "collected_at": snapshot.collected_at,
                          "payload": {"appid": appid, "months": months}}
                save_outcome(appid, record)
                failures_in_a_row = 0
            except AcquisitionError as exc:
                status = "http_" + str(exc.http_status) if exc.http_status else "unavailable"
                record = {"source": "steamcharts_monthly", "url": f"{SOURCE}/app/{appid}",
                          "params": {}, "collected_at": utc_now(), "status": status,
                          "payload": {"appid": appid, "months": []}}
                save_outcome(appid, record)
                checkpoint()
                if exc.http_status not in {404, 500, 502, 503, 504}:
                    raise
                failures_in_a_row += 1
                # A working control means errors may belong to individual pages.
                # A failed control means stop, even if other IDs remain.
                if failures_in_a_row >= 3 and (time.monotonic() - last_healthy >= 60 or failures_in_a_row >= 10):
                    check_health()
            attempted_now += 1
            if attempted_now % 10 == 0:
                report = checkpoint()
                print(f"History: {report['attempted']}/{len(appids)} IDs have outcomes; "
                      f"{report['status_counts'].get('observed', 0)} histories; "
                      f"{report['monthly_rows']} monthly rows", flush=True)
        return checkpoint()
    except (AcquisitionError, KeyboardInterrupt) as exc:
        stop_reason = str(exc) or "Interrupted; saved results can be resumed"
        checkpoint()
        raise
    finally:
        client.close()
        if archive:
            archive.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--interval", type=float, default=3, help="Minimum seconds between requests (at least 2)")
    parser.add_argument("--online", action="store_true", help="Contact Steam Charts; otherwise replay saved projections")
    parser.add_argument("--limit", type=int, help="Random pilot size; omit for the entire original cohort")
    parser.add_argument("--appid", type=int, nargs="+", help="Check named IDs already in the frozen study; diagnostic only")
    args = parser.parse_args()
    report = collect_history(args.data_dir, offline=not args.online, limit=args.limit, only_appids=args.appid, interval=args.interval)
    summary_fields = ("cohort_games", "attempted", "collection_complete", "status_counts",
                      "monthly_rows", "classroom_games_with_history",
                      "classroom_average_ratio_counts_by_offset", "network_requests", "stop_reason")
    print(json.dumps({k: report.get(k) for k in summary_fields}, indent=2))
    print("Tables and coverage details are saved under data/archive/player_history/.")


if __name__ == "__main__":
    main()
