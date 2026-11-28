"""Archived Steam-search enumeration attempt; not the main sampling frame."""
from __future__ import annotations
from collections import Counter
import csv
from html import unescape
from pathlib import Path
import re
from stat386_final_project.acquire import AcquisitionError, SEARCH_URL, SteamClient, load_json, save_json, utc_now
from stat386_final_project.clean import parse_release_date
from .pilot import SearchResults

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
    output = root / "supporting"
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


