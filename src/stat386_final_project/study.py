"""Build a pinned Indie reference frame and collect a reproducible research sample.

Use ``uv run python -m stat386_final_project.study --stage frame`` first, then
``--stage collect``. The frozen frame, selection order, audit, and raw responses
are saved; stages resume without repeating successful requests.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import gzip
from html import unescape
import json
from pathlib import Path
import random
import re
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from urllib.request import Request, urlopen

from .acquire import (AcquisitionError, CacheMissError, REVIEW_FILTERS, SEARCH_URL, SearchResults,
                      Snapshot, SteamClient, load_json, save_json, utc_now)
from .clean import clean_game, parse_release_date, validate_tables, write_tables

FRAME_PARAMS = {"count": 100, "tags": 492, "category1": 998,
                "sort_by": "Name_ASC", "infinite": 1,
                "cc": "us", "l": "english", "ignore_preferences": 1}


def parse_catalog_page(html: str) -> list[dict]:
    """Extract each search row's ID, title, and listed date, keeping raw dates."""
    rows = []
    for anchor in re.findall(r'<a\b[^>]*class="[^"]*search_result_row[^"]*"[^>]*>.*?</a>', html, flags=re.S):
        parser = SearchResults()
        parser.feed(anchor)
        if not parser.records:
            continue
        row = parser.records[0]
        match = re.search(r'<div\b[^>]*class="[^"]*search_released[^"]*"[^>]*>(.*?)</div>', anchor, flags=re.S)
        raw = unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip() if match else ""
        row.update(search_release_date_raw=raw, search_release_date=parse_release_date(raw),
                   indie_evidence="steam_search_Indie_tag_492")
        rows.append(row)
    return rows


def build_search_frame(data_dir: str | Path = "data", *, offline: bool = False) -> dict:
    """Walk every name-ordered result page and validate the returned offsets.

    The source is a changing public catalog, not an instantaneous census.
    Completion requires every page, a terminal page, and >=99% count coverage.
    Duplicate/count drift is recorded because this catalog can change mid-crawl.
    Previously saved successful pages resume without new requests.
    """
    root = Path(data_dir)
    output = root / "study"
    client = SteamClient(root / "raw", offline=offline)
    frame_path = output / "sampling_frame.json"
    if frame_path.exists():
        existing = load_json(frame_path)
        if existing.get("complete"):
            print(f"Reusing frozen frame: {len(existing['candidates'])} candidate IDs", flush=True)
            return existing
    by_id, pages, errors = {}, [], []
    offset = 0
    started = utc_now()
    terminal = False
    while offset <= 250000:
        snapshot = client.get("catalog_search", SEARCH_URL, {**FRAME_PARAMS, "start": offset})
        response = snapshot.payload
        if response.get("success") != 1 or not isinstance(response.get("results_html"), str):
            raise AcquisitionError(f"Unsuccessful frame page at offset {offset}")
        rows = parse_catalog_page(response["results_html"])
        total = response.get("total_count")
        if not isinstance(total, int) or total <= 0:
            raise AcquisitionError(f"Invalid catalog total at offset {offset}")
        ids = {r["appid"] for r in rows}
        if response.get("start") != offset:
            errors.append(f"Returned offset {response.get('start')} differs from requested {offset}")
        if len(ids) != len(rows):
            errors.append(f"Duplicate app IDs within offset {offset}")
        if not rows:
            if offset < total:
                errors.append(f"Empty page before reported end at {offset}/{total}")
            else:
                terminal = True
            pages.append({"offset": offset, "records": 0, "reported_total": total, "snapshot": snapshot.path})
            break
        for row in rows:
            row["first_observed_offset"] = offset
            by_id.setdefault(row["appid"], row)
        pages.append({"offset": offset, "records": len(rows), "reported_total": total,
                      "snapshot": snapshot.path})
        if len(pages) % 10 == 0:
            print(f"Frame: {len(by_id)} unique IDs; offset {offset}/{total}; gaps={len(errors)}", flush=True)
            save_json(output / "frame_progress.json", {"started_at": started, "last_offset": offset,
                      "unique_ids": len(by_id), "errors": errors, "pages_completed": len(pages)})
        if errors:
            break
        # Steam rounds start to page boundaries, even after a short last page.
        offset += 100
    candidates = sorted(by_id.values(), key=lambda r: r["appid"])
    pool = [r for r in candidates if r["search_release_date"] is None or
            "2020-01-01" <= r["search_release_date"] <= "2025-12-31"]
    maximum_total = max((p['reported_total'] for p in pages), default=0)
    count_coverage = len(candidates) / maximum_total if maximum_total else 0
    if count_coverage < 0.99:
        errors.append(f"Catalog count coverage below 99%: {count_coverage:.5f}")
    frame = {
        "schema_version": 1, "started_at": started, "finished_at": utc_now(),
        "complete": terminal and not errors, "errors": errors,
        "method": "exhaustive_name_ordered_search_pages_then_individual_random_permutation",
        "params": FRAME_PARAMS, "pages": pages, "catalog_unique_ids": len(candidates),
        "candidates": pool, "sampling_pool_size": len(pool),
        "catalog_release_year_counts": dict(Counter((r["search_release_date"] or "unknown")[:4] for r in candidates)),
        "pool_release_year_counts": dict(Counter((r["search_release_date"] or "unknown")[:4] for r in pool)),
        "network_requests": client.requests, "cache_hits": client.cache_hits,
        "count_coverage": count_coverage,
        "reported_total_range": [min((p['reported_total'] for p in pages), default=0), maximum_total],
        "duplicate_rows_across_pages": sum(p['records'] for p in pages)-len(candidates),
        "coverage": "Currently searchable US-region Indie-tagged game results; ignore_preferences=1; includes unknown dates for metadata screening. Delisted/region-hidden/unindexed games and indie games without this tag are outside the frame.",
        "date_screening": "Search-listed dates outside 2020-2025 are outside the frame definition. Unknown dates remain eligible for Store screening. Store dates and paid/product eligibility are rechecked after randomization.",
        "dynamic_catalog_note": "Enumeration covers a collection interval; offset/count checks cannot recover every item removed or inserted behind the cursor. Count coverage measures agreement with reported totals, not proof of identity-level completeness.",
    }
    # Keep the complete observed catalog, including excluded years, for auditing.
    save_json(output / "catalog_observed.json.gz", {"candidates": candidates})
    save_json(frame_path, frame)
    with (output / "sampling_frame.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(pool[0]) if pool else ["appid"])
        writer.writeheader()
        writer.writerows(pool)
    print(f"Frame finished: complete={frame['complete']}; catalog={len(candidates)}; pool={len(pool)}; errors={errors}", flush=True)
    if not frame["complete"]:
        raise AcquisitionError("Frame incomplete; inspect sampling_frame.json before collecting")
    return frame


CATALOG_REVISION = "6c21457b9ebf0a6a7f5b91e11281d65d456ea30e"
CATALOG_SHA256 = "1b48008b01a799d82385d6e66ba0cb65dd477b6aa4b6c2ec8c443025ab6880ad"
CATALOG_URL = f"https://huggingface.co/datasets/FronkonGames/steam-games-dataset/resolve/{CATALOG_REVISION}/games.csv"


def bundle_snapshots(data_dir: str | Path = "data") -> dict:
    """Bundle shareable response bytes and their SHA-256 provenance into one ZIP.

    Original files are read, never removed. Private review responses, full Store
    HTML, failure bodies, and the large upstream CSV are excluded by an allowlist.
    """
    root = Path(data_dir)
    folders = [root / "raw" / name for name in (
        "store", "steamspy", "players", "search", "catalog_search", "frame_probe",
        "steamspy_listing", "steamspy_catalog")]
    folders += [root / "source_summaries" / name for name in ("reviews", "store_tags")]
    files = sorted(p for folder in folders if folder.exists() for p in folder.iterdir()
                   if p.is_file() and (p.name.endswith(".json") or p.name.endswith(".json.gz")))
    if not files:
        raise AcquisitionError("No permitted loose snapshots to archive")
    destination = root / "snapshots.zip"
    temporary = root / "snapshots.zip.tmp"
    entries = []
    with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            body = path.read_bytes()
            record = json.loads(gzip.decompress(body) if path.suffix == ".gz" else body)
            if not all(k in record for k in ("source", "url", "params", "collected_at", "payload")):
                raise AcquisitionError(f"Snapshot provenance incomplete: {path}")
            member = path.relative_to(root).as_posix()
            if member.startswith("source_summaries/reviews/"):
                if set(record["payload"].get("response", {})) != {"query_summary"}:
                    raise AcquisitionError(f"Review projection contains unexpected fields: {path}")
            if member.startswith("source_summaries/store_tags/"):
                if set(record["payload"]) != {"appid", "tags"}:
                    raise AcquisitionError(f"Tag projection contains unexpected fields: {path}")
            archive.writestr(member, body)
            entries.append({"path": member, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()})
        manifest = {"schema_version": 1, "created_at": utc_now(), "snapshot_count": len(entries),
                    "entries": entries,
                    "provenance": "Original response envelopes are unchanged and retain source URLs, request parameters, collection timestamps, and payloads.",
                    "excluded": ["raw/reviews", "raw/store_tags", "raw/failures", "external"]}
        archive.writestr("MANIFEST.json", json.dumps(manifest, indent=2))
    with ZipFile(temporary) as archive:
        if archive.testzip() is not None:
            raise AcquisitionError("Snapshot ZIP integrity check failed")
        for entry in entries:
            if hashlib.sha256(archive.read(entry["path"])).hexdigest() != entry["sha256"]:
                raise AcquisitionError(f"Archived snapshot differs: {entry['path']}")
    temporary.replace(destination)
    return {"path": str(destination), "snapshots": len(entries), "bytes": destination.stat().st_size,
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(), "originals_preserved": True}


def catalog_header(header: list[str]) -> list[str]:
    """Repair the pinned source's joined Discount/DLC header, never shift silently."""
    result = list(header)
    if "DiscountDLC count" in result:
        index = result.index("DiscountDLC count")
        result[index:index + 1] = ["Discount", "DLC count"]
    for required in ("AppID", "Name", "Release date", "Genres", "Tags"):
        if required not in result:
            raise AcquisitionError(f"Reference catalog lacks required column {required}")
    return result


def build_frame(data_dir: str | Path = "data", *, offline: bool = False) -> dict:
    """Build a stable ID-only sampling frame from a checksum-pinned public catalog.

    The source is MIT-labeled and its CSV was published June 20, 2026. Only
    identifiers, names, dates, and Indie inclusion evidence are used; popularity,
    ownership, review, price, and player outcomes are freshly collected separately.
    """
    root = Path(data_dir)
    output = root / "study"
    frame_path = output / "sampling_frame.json"
    if frame_path.exists():
        existing = load_json(frame_path)
        if existing.get("complete") and existing.get("catalog_sha256") == CATALOG_SHA256:
            print(f"Reusing pinned frame: {len(existing['candidates'])} IDs", flush=True)
            return existing
    source = root / "external" / "steam_catalog.csv"
    source.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        if offline:
            raise AcquisitionError("No frozen frame or local reference catalog for offline reconstruction")
        partial = source.with_suffix(".part")
        digest = hashlib.sha256()
        size = 0
        with urlopen(Request(CATALOG_URL, headers={"User-Agent": "STAT386-Indie-Research/0.1"}), timeout=60) as response, partial.open("wb") as stream:
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                if size % (50 * 1024 * 1024) == 0:
                    print(f"Reference catalog downloaded: {size // (1024 * 1024)} MiB", flush=True)
        if digest.hexdigest() != CATALOG_SHA256:
            raise AcquisitionError("Reference catalog SHA-256 mismatch; frame was not built")
        partial.replace(source)
    else:
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != CATALOG_SHA256:
                raise AcquisitionError("Local reference catalog checksum mismatch")
    started = utc_now()
    rows_seen, duplicate_ids = 0, 0
    observed, candidates = {}, {}
    exclusions = Counter()
    csv.field_size_limit(10_000_000)
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        original_header = next(reader)
        header = catalog_header(original_header)
        for line, values in enumerate(reader, 2):
            rows_seen += 1
            if len(values) != len(header):
                raise AcquisitionError(f"Catalog record {line}: {len(values)} values for {len(header)} fields")
            row = dict(zip(header, values))
            if not row["AppID"].isdigit():
                raise AcquisitionError(f"Invalid catalog appid at record {line}")
            appid = int(row["AppID"])
            date = parse_release_date(row["Release date"])
            tags = {t.strip() for t in row["Tags"].split(",") if t.strip()}
            genres = {g.strip() for g in row["Genres"].split(",") if g.strip()}
            evidence = ("catalog_snapshot_Indie_tag" if "Indie" in tags else
                        "catalog_snapshot_genre_fallback" if not tags and "Indie" in genres else None)
            compact = {"appid": appid, "name": row["Name"], "frame_release_date": date,
                       "frame_release_date_raw": row["Release date"], "indie_evidence": evidence}
            if appid in observed:
                duplicate_ids += 1
                if observed[appid] != compact:
                    raise AcquisitionError(f"Conflicting duplicate appid in reference catalog: {appid}")
            observed[appid] = compact
            if evidence is None:
                exclusions["not_Indie_in_reference"] += 1
            elif date is not None and not "2020-01-01" <= date <= "2025-12-31":
                exclusions["outside_reference_date_window"] += 1
            else:
                candidates[appid] = compact
    pool = sorted(candidates.values(), key=lambda r: r["appid"])
    years = dict(Counter((r["frame_release_date"] or "unknown")[:4] for r in pool))
    errors = []
    if any(str(year) not in years for year in range(2020, 2026)):
        errors.append("A required release year is absent from the reference frame")
    frame = {
        "schema_version": 2, "started_at": started, "finished_at": utc_now(),
        "complete": not errors, "errors": errors,
        "method": "pinned_reference_catalog_then_individual_random_permutation",
        "catalog_url": CATALOG_URL, "catalog_revision": CATALOG_REVISION,
        "catalog_sha256": CATALOG_SHA256, "catalog_published_at": "2026-06-20T03:23:47Z",
        "catalog_source": "FronkonGames/steam-games-dataset", "source_license_label": "MIT",
        "source_card": f"https://huggingface.co/datasets/FronkonGames/steam-games-dataset/blob/{CATALOG_REVISION}/README.md",
        "catalog_records": rows_seen, "catalog_unique_ids": len(observed), "duplicate_ids": duplicate_ids,
        "header_repair": {"original": original_header, "corrected": header,
                          "reason": "Pinned CSV joins Discount and DLC count headings despite separate row values; every row length is checked after repair."},
        "frame_exclusion_counts": dict(exclusions), "sampling_pool_size": len(pool),
        "pool_release_year_counts": years,
        "indie_evidence_counts": dict(Counter(r["indie_evidence"] for r in pool)),
        "candidates": pool,
        "coverage": "Games labeled Indie in the June 20, 2026 published reference catalog (community tag, or genre only when reference tags are absent), with listed releases 2020-2025 or unknown dates screened against live Store metadata. Not a census of all indie games or all current Steam listings.",
        "scope_change": "Rate-limited Steam search enumeration was incomplete and was not used to select the study. A versioned published catalog supplies ID/date/Indie evidence only; all study outcomes come from the acquisition APIs.",
        "date_screening": "Frame eligibility uses reference-listed dates. Unknown dates are retained for live screening. Reference/live disagreements are recorded; games absent from this snapshot cannot be sampled.",
    }
    save_json(output / "catalog_observed.json.gz", {"candidates": list(observed.values())})
    save_json(frame_path, frame)
    with (output / "sampling_frame.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(pool[0]))
        writer.writeheader()
        writer.writerows(pool)
    print(f"Pinned frame: {rows_seen} records; {len(pool)} candidates; years={years}; errors={errors}", flush=True)
    if errors:
        raise AcquisitionError("Reference frame validation failed")
    return frame


def collect_study(data_dir: str | Path = "data", *, target: int = 1000,
                  seed: int = 386, offline: bool = False, prepare: bool = True) -> dict:
    """Collect eligible games in a frozen, individual-ID random order.

    Failed sources never become zeros. Metadata failures stay in the audit;
    retained games with missing secondary sources remain in the dataset. Source
    failure rates must be reported before making population generalizations.
    """
    root = Path(data_dir)
    output = root / "study"
    frame = load_json(output / "sampling_frame.json")
    if not frame.get("complete"):
        raise AcquisitionError("A complete frame is required before sampling")
    if target < 1:
        raise ValueError("Target must be positive")
    known_failures = {}
    if offline:
        live_report_paths = [output / "study_collection.json", output / "study_validation.json"]
        live_report_path = next((p for p in live_report_paths if p.exists() and load_json(p).get("collection_complete")), None)
        if live_report_path is None:
            raise AcquisitionError("Offline rebuild requires a completed online collection")
        live_report = load_json(live_report_path)
        if not live_report.get("collection_complete") or live_report.get("target") != target:
            raise AcquisitionError("Offline rebuild requires a completed collection with the same target")
        known_failures = {a["appid"]: a.get("source_errors", {}) for a in live_report["audit"]}
    month_counts = Counter((r.get("frame_release_date") or r.get("search_release_date") or "unknown")[:7]
                           for r in frame["candidates"])
    candidates = sorted(frame["candidates"], key=lambda r: r["appid"])
    random.Random(seed).shuffle(candidates)
    order = {"seed": seed, "target": target, "frame_finished_at": frame["finished_at"],
             "method": "Seeded random permutation of individual IDs, screened in that order; not random pages or popularity ranks.",
             "appids": [r["appid"] for r in candidates]}
    order_path = output / "selection_order.json"
    if order_path.exists() and load_json(order_path) != order:
        raise AcquisitionError("Existing frozen selection differs; use a separate data directory for another design")
    save_json(order_path, order)
    client = SteamClient(root / "raw", offline=offline)
    games, tags, audit = [], [], []
    started = utc_now()

    def fetch_source(source, fetch, appid):
        if source in known_failures.get(appid, {}):
            # Reproduce the recorded nonresponse; private error/HTML bodies are
            # not needed in a public checkout. Unexpected cache gaps still stop.
            raise AcquisitionError(known_failures[appid][source])
        return fetch(appid)

    def checkpoint():
        validation = validate_tables(games, tags)
        source_windows = {}
        for source in ("store", "steamspy", "reviews", "players"):
            times = [g[f"{source}_collected_at"] for g in games if g[f"{source}_collected_at"]]
            source_windows[source] = {"first": min(times), "last": max(times)} if times else None
        report = {
            "schema_version": 1, "started_at": started, "updated_at": utc_now(),
            "target": target, "retained": len(games), "attempted": len(audit),
            "collection_complete": len(games) >= target,
            "prepared_tables": prepare,
            "complete_four_source_records": sum(all(g[f"{s}_status"] == "ok" for s in ("store", "steamspy", "reviews", "players")) for g in games),
            "status_counts": dict(Counter(a["status"] for a in audit)),
            "exclusion_reasons": dict(Counter(a["reason"] for a in audit if a["status"] == "excluded")),
            "source_failure_counts": dict(Counter(s for a in audit for s in a.get("source_errors", {}))),
            "frame_pool_size": len(candidates), "frame_year_counts": frame["pool_release_year_counts"],
            "frame_month_counts": dict(month_counts),
            "frame_coverage": frame["coverage"], "selection": {k:v for k,v in order.items() if k != "appids"},
            "review_filters": REVIEW_FILTERS, "tag_frequency_filter": None,
            "network_requests": client.requests, "cache_hits": client.cache_hits,
            "source_collection_windows": source_windows,
            "validation": validation, "audit": audit,
            "limitations": [
                "Frame covers searchable Indie-tagged games, not all independent developers or delisted games.",
                "Eligibility and source failures can affect the realized sample; see the complete audit.",
                "Ownership is an uncertain potentially stale range, not sales. Zero playtime can mean insufficient data.",
                "Every returned tag is preserved, but provider coverage is not guaranteed exhaustive.",
                "Current concurrency observations occur at different times and do not establish historical retention.",
                "Raw reviewer records remain private; shared exact summary projections support offline reconstruction.",
            ],
        }
        if not offline or len(games) >= target:
            if prepare:
                write_tables(output, games, tags, prefix="study")
            report_name = (("study_validation_offline.json" if offline else "study_validation.json") if prepare
                           else ("acquisition_check.json" if offline else "study_collection.json"))
            save_json(output / report_name, report)
        return report

    for rank, candidate in enumerate(candidates, 1):
        appid = candidate["appid"]
        event = {"appid": appid, "selection_rank": rank, "candidate_name": candidate["name"],
                 "frame_release_date": candidate.get("frame_release_date", candidate.get("search_release_date")), "sources": {}}
        snapshots = {}
        try:
            snapshots["store"] = fetch_source("store", client.fetch_store_details, appid)
        except CacheMissError:
            raise
        except AcquisitionError as exc:
            event.update(status="source_failed", reason=str(exc), source_errors={"store": str(exc)})
            audit.append(event)
            if exc.http_status == 429:
                checkpoint()
                raise AcquisitionError("Store rate-limited collection; saved progress, resume after cooldown") from exc
            continue
        event["sources"]["store"] = snapshots["store"].path
        _, _, reason = clean_game(appid, snapshots, candidate)
        if reason:
            event.update(status="excluded", reason=reason)
            audit.append(event)
            continue
        # Different providers can respond concurrently; SteamClient's per-host
        # locks still serialize and pace reviews/players on the same Steam host.
        rate_limited_source = None
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = {source: pool.submit(fetch_source, source, fetch, appid) for source, fetch in (
                ("steamspy", client.fetch_steamspy), ("reviews", client.fetch_reviews),
                ("players", client.fetch_current_players))}
            for source, future in pending.items():
                try:
                    snapshots[source] = future.result()
                except CacheMissError:
                    raise
                except AcquisitionError as exc:
                    event.setdefault("source_errors", {})[source] = str(exc)
                    if exc.http_status == 429:
                        rate_limited_source = source
        if rate_limited_source:
            event.update(status="source_failed", reason=f"{rate_limited_source} rate limit")
            event["sources"] = {s: value.path for s, value in snapshots.items()}
            audit.append(event)
            checkpoint()
            raise AcquisitionError(f"{rate_limited_source} rate-limited collection; saved progress, resume after cooldown")
        spy_tags = snapshots["steamspy"].payload.get("tags") if "steamspy" in snapshots else None
        if not isinstance(spy_tags, dict) or not spy_tags:
            try:
                snapshots["store_tags"] = fetch_source("store_tags", client.fetch_store_tags, appid)
            except CacheMissError:
                raise
            except AcquisitionError as exc:
                event.setdefault("source_errors", {})["store_tags"] = str(exc)
                if exc.http_status == 429:
                    event.update(status="source_failed", reason="store_tags rate limit")
                    audit.append(event)
                    checkpoint()
                    raise AcquisitionError("Store tag fallback rate-limited; saved progress") from exc
        event["sources"] = {s: value.path for s, value in snapshots.items()}
        game, game_tags, reason = clean_game(appid, snapshots, candidate, require_indie=True)
        if reason:
            event.update(status="excluded", reason=reason)
        else:
            game["selection_rank"] = rank
            game["frame_indie_basis"] = candidate["indie_evidence"]
            game["frame_release_date"] = candidate.get("frame_release_date", candidate.get("search_release_date"))
            game["frame_store_date_match"] = game["frame_release_date"] == game["release_date"]
            games.append(game)
            tags.extend(game_tags)
            event.update(status="retained", quality_flags=game["quality_flags"])
            print(f"Study {len(games)}/{target}; screened={rank}; appid={appid}; reviews={game['review_total']}; tags={len(game_tags)}", flush=True)
        audit.append(event)
        if len(games) % 10 == 0 or len(games) >= target:
            checkpoint()
        if len(games) >= target:
            break
    report = checkpoint()
    if not report["collection_complete"] or report["validation"]["errors"]:
        raise AcquisitionError("Study incomplete or validation failed; inspect saved audit")
    return report


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["frame", "collect", "all"], default="all")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--target", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=386)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--acquire-only", action="store_true", help="Collect/screen responses without writing prepared tables")
    args = parser.parse_args()
    if args.stage in {"frame", "all"}:
        build_frame(args.data_dir, offline=args.offline)
    if args.stage in {"collect", "all"}:
        report = collect_study(args.data_dir, target=args.target, seed=args.seed, offline=args.offline, prepare=not args.acquire_only)
        print(json.dumps({k: report[k] for k in ("attempted", "retained", "collection_complete", "complete_four_source_records", "validation")}, indent=2))


if __name__ == "__main__":
    main()
