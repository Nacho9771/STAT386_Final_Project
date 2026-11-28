"""Archived 25-game access pilot. Not used for the final analysis sample."""
from __future__ import annotations
import argparse
from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import random
import sys
from typing import Any
from stat386_final_project.acquire import (AcquisitionError, Snapshot, SteamClient,
    SPY_URL, SEARCH_URL, REVIEW_FILTERS, save_json, utc_now)
from stat386_final_project.clean import clean_game, validate_tables, write_tables

class SearchResults(HTMLParser):
    """Read app IDs and names from Steam's search HTML inside its JSON response."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.records: list[dict] = []
        self.current: dict | None = None
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "search_result_row" in a.get("class", "").split():
            value = a.get("data-ds-appid", "")
            self.current = {"appid": int(value), "name": ""} if value.isdigit() else None
        if tag == "span" and "title" in a.get("class", "").split():
            self.in_title = True

    def handle_data(self, data):
        if self.current is not None and self.in_title:
            self.current["name"] += data

    def handle_endtag(self, tag):
        if tag == "span":
            self.in_title = False
        if tag == "a" and self.current is not None:
            self.records.append(self.current)
            self.current = None


def discover_candidates(client: SteamClient, *, seed: int = 386,
                        search_pages: int = 5) -> tuple[list[dict], dict]:
    """Probe SteamSpy listings, falling back on seeded Steam search page offsets.

    Search pages are a bounded validation frame, not a complete population census.
    The owner-sorted bulk page is diagnostic only, never used to select the pilot.
    """
    diagnostics: dict[str, Any] = {}
    for listing in ("tag", "genre"):
        try:
            snapshot = client.get("steamspy_listing", SPY_URL, {"request": listing, listing: "Indie"})
            candidates = [{"appid": int(v["appid"]), "name": v.get("name", ""),
                           "indie_evidence": f"steamspy_{listing}_Indie"}
                          for v in snapshot.payload.values()
                          if isinstance(v, dict) and str(v.get("appid", "")).isdigit()
                          and int(v["appid"]) != 999999]
            diagnostics[listing] = {"records": len(candidates), "snapshot": snapshot.path}
            if candidates:
                diagnostics["method"] = f"steamspy_{listing}_listing_validation_sample"
                return candidates, diagnostics
        except AcquisitionError as exc:
            diagnostics[listing] = {"error": str(exc)}
    try:
        bulk = client.get("steamspy_catalog", SPY_URL, {"request": "all", "page": 0})
        diagnostics["bulk_probe"] = {"records": len(bulk.payload), "snapshot": bulk.path,
                                     "used_for_sampling": False}
    except AcquisitionError as exc:
        diagnostics["bulk_probe"] = {"error": str(exc)}
    search_params = {"start": 0, "count": 50, "tags": 492, "category1": 998,
                     "sort_by": "Released_DESC", "infinite": 1, "cc": "us", "l": "english"}

    def read_search(offset):
        result = client.get("search", SEARCH_URL, {**search_params, "start": offset})
        if result.payload.get("success") != 1 or not isinstance(result.payload.get("results_html"), str):
            raise AcquisitionError("Steam search did not return a successful results page")
        parser = SearchResults()
        parser.feed(result.payload["results_html"])
        total = result.payload.get("total_count")
        if not isinstance(total, int) or total <= 0:
            raise AcquisitionError("Steam search catalog size unavailable")
        return parser.records, total, result.path

    _, total, count_path = read_search(0)
    page_count = (total + 49) // 50
    offsets = sorted(random.Random(seed).sample(range(page_count), min(search_pages, page_count)))
    candidates_by_id = {}
    pages = []
    for page in offsets:
        rows, _, path = read_search(page * 50)
        pages.append({"offset": page * 50, "records": len(rows), "snapshot": path})
        for row in rows:
            row["indie_evidence"] = "steam_search_Indie_tag_492"
            candidates_by_id[row["appid"]] = row
    if not candidates_by_id:
        raise AcquisitionError("SteamSpy listings and Steam search returned no candidates")
    diagnostics.update(method="seeded_steam_search_pages_validation_sample", search_total=total,
                       search_count_snapshot=count_path, pages=pages,
                       coverage="Bounded pages of currently searchable games; not a full catalog.")
    return list(candidates_by_id.values()), diagnostics


def run_pilot(output_dir: str | Path = "data", *, limit: int = 25, seed: int = 386,
              search_pages: int = 5, appids: list[int] | None = None,
              offline: bool = False, refresh: bool = False,
              max_attempts: int = 150) -> dict:
    """Build game/tag tables, an audit trail, a dictionary, and validation results.

    All eligibility failures and source failures are recorded. Eligible games
    with missing secondary sources are retained with missing values, not zeros.
    Reuse the same arguments and ``offline=True`` to reproduce the saved run.
    """
    if not 1 <= limit <= max_attempts or search_pages < 1:
        raise ValueError("Require 1 <= limit <= max_attempts and search_pages >= 1")
    root = Path(output_dir)
    client = SteamClient(root / "raw", offline=offline, refresh=refresh)
    started = utc_now()
    if appids is None:
        candidates, discovery = discover_candidates(client, seed=seed, search_pages=search_pages)
    else:
        candidates = [{"appid": i, "name": "", "indie_evidence": "explicit_appid"}
                      for i in dict.fromkeys(appids)]
        discovery = {"method": "explicit_ids_validation_sample"}
    random.Random(seed).shuffle(candidates)
    candidate_path = root / "archive" / "pilot" / "pilot_candidates.json"
    save_json(candidate_path, {"seed": seed, "discovery": discovery, "candidates": candidates})
    games, tags, audit = [], [], []
    for candidate in candidates[:max_attempts]:
        appid = candidate["appid"]
        event: dict[str, Any] = {"appid": appid, "candidate_name": candidate["name"],
                                 "indie_evidence": candidate["indie_evidence"], "sources": {}}
        snapshots = {}
        try:
            snapshots["store"] = client.fetch_store_details(appid)
        except AcquisitionError as exc:
            event.update(status="source_failed", reason=str(exc), source_errors={"store": str(exc)})
            audit.append(event)
            print(f"{appid}: store unavailable", flush=True)
            continue
        # Check release/product/price before spending requests on other sources.
        _, _, preliminary = clean_game(appid, snapshots, candidate)
        if preliminary:
            event.update(status="excluded", reason=preliminary,
                         sources={"store": snapshots["store"].path})
            audit.append(event)
            print(f"{appid}: excluded ({preliminary})", flush=True)
            continue
        for source, fetch in (("steamspy", client.fetch_steamspy),
                              ("reviews", client.fetch_reviews),
                              ("players", client.fetch_current_players)):
            try:
                snapshots[source] = fetch(appid)
            except AcquisitionError as exc:
                event.setdefault("source_errors", {})[source] = str(exc)
        event["sources"] = {name: s.path for name, s in snapshots.items()}
        game, game_tags, exclusion = clean_game(appid, snapshots, candidate, require_indie=True)
        if exclusion:
            event.update(status="excluded", reason=exclusion)
        else:
            games.append(game)
            tags.extend(game_tags)
            event.update(status="retained", quality_flags=game["quality_flags"])
            print(f"{len(games)}/{limit}: {game['name']} | reviews={game['review_total']} | tags={len(game_tags)}", flush=True)
        audit.append(event)
        if len(games) >= limit:
            break
    validation = validate_tables(games, tags)
    report = {
        "schema_version": 1,
        "started_at": started, "finished_at": utc_now(), "seed": seed,
        "requested_games": limit, "candidate_count": len(candidates),
        "attempted": len(audit), "retained": len(games),
        "status_counts": dict(Counter(a["status"] for a in audit)),
        "exclusion_reasons": dict(Counter(a["reason"] for a in audit if a["status"] == "excluded")),
        "source_failure_counts": dict(Counter(
            source for a in audit for source in a.get("source_errors", {}))),
        "complete_four_source_records": sum(all(g[f"{s}_status"] == "ok" for s in ("store", "steamspy", "reviews", "players")) for g in games),
        "network_requests": client.requests, "cache_hits": client.cache_hits,
        "offline": offline, "discovery": discovery, "review_filters": REVIEW_FILTERS,
        "configuration": {"limit": limit, "seed": seed, "search_pages": search_pages,
                          "max_attempts": max_attempts, "appids": appids,
                          "release_window": ["2020-01-01", "2025-12-31"],
                          "currency": "USD", "tag_frequency_filter": None},
        "source_documentation": {
            "steamspy": "https://steamspy.com/api.php",
            "steamspy_limitations": "https://steamspy.com/about",
            "reviews": "https://partner.steamgames.com/doc/webapi/IUserReviewsService",
            "players": "https://partner.steamgames.com/doc/webapi/ISteamUserStats",
            "steam_store_robots": "https://store.steampowered.com/robots.txt",
            "steam_web_api_terms": "https://steamcommunity.com/dev/apiterms",
            "guidance_checked_on": "2026-11-21",
            "notes": "Store robots did not disallow search/appdetails. SteamSpy robots returned HTTP 403; its public API documentation explicitly supplies endpoints and pacing. Robots guidance alone is not a redistribution license.",
        },
        "validation": validation, "audit": audit,
        "limitations": [
            "Validation pilot only; not a representative sample or a full Indie catalog.",
            "All returned tags are kept; provider tag coverage may be incomplete or truncated.",
            "SteamSpy owners are uncertain ownership ranges, not sales; source recovery may affect freshness.",
            "Current players are instantaneous online concurrency. SteamSpy ccu is yesterday's reported peak.",
            "No all-time peak or historical post-peak observations are supplied by these endpoints.",
            "Review raw responses include public user records and are excluded from Git; exported tables contain aggregates only.",
        ],
    }
    write_tables(root / "archive" / "pilot", games, tags)
    report_name = "pilot_validation_offline.json" if offline else "pilot_validation.json"
    save_json(root / "archive" / "pilot" / report_name, report)
    return report


def main() -> None:
    # Windows consoles may default to cp1252; Steam titles are multilingual.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="data")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--seed", type=int, default=386)
    parser.add_argument("--search-pages", type=int, default=5)
    parser.add_argument("--max-attempts", type=int, default=150)
    parser.add_argument("--appids", type=int, nargs="+", help="Explicit IDs for access/edge-case checks only")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    report = run_pilot(**vars(args))
    print(json.dumps({k: report[k] for k in ("attempted", "retained", "complete_four_source_records", "network_requests", "cache_hits", "validation")}, indent=2))
    if report["retained"] < args.limit or report["validation"]["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
