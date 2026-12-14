"""A separate, resumable expansion of the November study.

Run a fresh 200-game pilot:
    python -m stat386_final_project.collect2 --limit 200
Continue the SAME run toward 10,000 eligible games:
    python -m stat386_final_project.collect2 --limit 10000

Only filenames ending in 2 are exported. The original tables are never written.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import time
from types import SimpleNamespace
from zipfile import ZipFile

from .acquire import AcquisitionError, Snapshot, SteamClient, load_json, save_json, utc_now
from .clean import clean_game, release_bounds, screen_content, validate_tables


@contextmanager
def collection_lock(path):
    """Prevent two local processes from writing this collection simultaneously."""
    with path.open("a+b") as stream:
        stream.seek(0)
        stream.write(b"0")
        stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def read_progress(path):
    """Recover complete per-game checkpoints; remove only an interrupted last line."""
    records = []
    if path.exists():
        with path.open("r+b") as stream:
            while True:
                offset = stream.tell()
                line = stream.readline()
                if not line:
                    break
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    if stream.read():
                        raise AcquisitionError("Checkpoint corruption before the last line")
                    stream.truncate(offset)
                    break
                records.append(record)
                if not line.endswith(b"\n"):
                    stream.seek(0, os.SEEK_END)
                    stream.write(b"\n")
                    break
    ids = [r["appid"] for r in records]
    if len(ids) != len(set(ids)):
        raise AcquisitionError("Duplicate app IDs in the collection checkpoint")
    return records


def write_csv(path, rows, fields):
    """Write a whole export atomically; lists stay JSON arrays and missing stays blank."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                             for k, v in row.items()})
    temporary.replace(path)


def export_progress(root, records, config, client, elapsed, new_games, stop_reason=None):
    """Rebuild version-2 CSVs and one readable audit from completed checkpoints."""
    games = [r["game"] for r in records if r.get("game")]
    tags = [t for r in records for t in r.get("tags", [])]
    safe_ids = {r["appid"] for r in records if r.get("decision") == "include"}
    safe_games = [g for g in games if g["appid"] in safe_ids]
    safe_tags = [t for t in tags if t["appid"] in safe_ids]
    schema = root / "final/data_dictionary.json"
    if schema.exists():
        original = load_json(schema)
    else:
        from importlib.resources import files
        original = json.loads(files("stat386_final_project").joinpath("resources/data_dictionary.json").read_text(encoding="utf-8"))
    window_key = f"reviews_first_{config.get('review_window_days', 90)}_days"
    game_fields = original["columns_by_file"]["games.csv"] + [window_key, window_key + "_collected_at"]
    tag_fields = original["columns_by_file"]["game_tags.csv"]
    for folder, name, rows, fields in (
        ("final", "games2.csv", safe_games, game_fields),
        ("final", "game_tags2.csv", safe_tags, tag_fields),
        ("supporting", "study_games2.csv", games, game_fields),
        ("supporting", "study_game_tags2.csv", tags, tag_fields),
    ):
        write_csv(root / folder / name, rows, fields)
    validation = validate_tables(games, tags) if games else {"errors": [], "game_rows": 0}
    source_windows = {}
    for source in ("store", "steamspy", "reviews", "players"):
        times = [g[f"{source}_collected_at"] for g in games if g[f"{source}_collected_at"]]
        source_windows[source] = {"first": min(times), "last": max(times)} if times else None
    counts = Counter(r.get("decision") for r in records if r.get("game"))
    report = {"configuration": config, "updated_at": utc_now(), "attempted": len(records),
              "retained_before_content_screen": len(games), "included_games": len(safe_games),
              "tag_rows": len(safe_tags), "complete": len(games) >= config["target"],
              "stop_reason": stop_reason, "content_decisions": dict(counts),
              "exclusions": dict(Counter(r["reason"] for r in records if r.get("reason"))),
              "source_failures": dict(Counter(s for r in records for s in r.get("errors", {}))),
              "source_collection_windows": source_windows, "validation": validation,
              "last_batch": {"network_requests": client.requests, "cache_hits": client.cache_hits,
                             "elapsed_seconds": round(elapsed, 2), "new_eligible_games": new_games,
                             "seconds_per_new_game": round(elapsed / new_games, 2) if new_games else None},
              "audit": [{k: v for k, v in r.items() if k not in {"game", "tags"}} for r in records],
              "notes": ["Partial exports are checkpoints; check complete and the configured target.",
                        "Ownership bounds are source estimates; no exact counts were inferred.",
                        "Real zeros are retained; invalid or failed observations are blank and flagged."]}
    previous_path = root / "supporting/collection2.json"
    previous = load_json(previous_path) if previous_path.exists() else {}
    report["last_online_batch"] = report["last_batch"] if client.requests else previous.get("last_online_batch")
    report["source_archive"] = previous.get("source_archive")
    report["pilot"] = previous.get("pilot")
    if report["pilot"] is None and len(games) >= 200:
        report["pilot"] = {"eligible_games": len(games), "attempted": len(records),
                           **report["last_batch"], "completed_at": utc_now(),
                           "estimated_seconds_for_remaining": round(elapsed / new_games * (config["target"] - len(games))) if new_games else None}
    save_json(root / "supporting/collection2.json", report)
    dictionary = {**original,
                  "unit_of_observation": {"games2.csv": "one screened game", "game_tags2.csv": "one returned game-tag pair"},
                  "columns_by_file": {"games2.csv": game_fields, "game_tags2.csv": tag_fields},
                  "fields": {**original["fields"],
                             window_key: f"Currently available Steam-purchase reviews created in the {config.get('review_window_days', 90)} UTC calendar days starting on the listed Store release date; blank if unavailable or follow-up incomplete. Not exact historic sales or point-in-time totals.",
                             window_key + "_collected_at": "UTC collection time for this windowed review summary; query boundaries are saved with the source response."},
                  "preparation": "Collection 2; all returned tags retained, same classroom screen, no replacement for content exclusions.",
                  "screening_audit": "../supporting/collection2.json"}
    save_json(root / "final/data_dictionary2.json", dictionary)
    if validation["errors"]:
        raise AcquisitionError(f"Collection 2 validation failed: {validation['errors']}")
    return report


def rebuild_collection2(data_dir="data"):
    """Rebuild only the 2-suffixed exports from the shared audit and ZIP, offline."""
    root = Path(data_dir)
    audit = load_json(root / "supporting/collection2.json")
    frame_path = root / "supporting/sampling_frame.json"
    if hashlib.sha256(frame_path.read_bytes()).hexdigest() != audit["configuration"]["frame_sha256"]:
        raise AcquisitionError("Sampling frame differs from this collection's saved configuration")
    frame = load_json(frame_path)
    candidates = {r["appid"]: r for r in frame["candidates"]}
    config = audit["configuration"]
    days = config.get("review_window_days", 90)
    window_key = f"reviews_first_{days}_days"
    records = []
    with ZipFile(root / "source/snapshots2.zip") as archive:
        manifest = json.loads(archive.read("MANIFEST.json"))
        hashes = {r["path"]: r["sha256"] for r in manifest["entries"]}
        for event in audit["audit"]:
            record = dict(event)
            if "decision" in event:
                snapshots = {}
                for source, info in event["sources"].items():
                    name = info["path"].replace("\\", "/")
                    if "!/" in name:
                        member = name.split("!/", 1)[1]
                    else:
                        folder = "source_summaries" if "/source_summaries/" in name else "raw"
                        member = folder + "/" + name.split("/" + folder + "/", 1)[1]
                    if member not in hashes:
                        raise AcquisitionError("The archive does not cover this checkpoint yet; wait for the active collection to finish or stop")
                    body = archive.read(member)
                    if hashlib.sha256(body).hexdigest() != hashes[member]:
                        raise AcquisitionError(f"Source checksum mismatch: {member}")
                    saved = json.loads(gzip.decompress(body) if member.endswith(".gz") else body)
                    snapshots[source] = Snapshot(saved["payload"], saved["collected_at"], info["path"])
                appid = event["appid"]
                candidate = candidates[appid]
                game, tags, reason = clean_game(appid, snapshots, candidate, require_indie=True,
                                                release_start=config["release_start"], release_end=config["release_end"])
                if reason:
                    raise AcquisitionError(f"Saved eligible game {appid} no longer passes preparation: {reason}")
                window = snapshots.get(window_key)
                game.update(steam_store_url=f"https://store.steampowered.com/app/{appid}/",
                            selection_rank=event["selection_rank"], frame_indie_basis=candidate["indie_evidence"],
                            frame_release_date=candidate.get("frame_release_date"),
                            frame_store_date_match=candidate.get("frame_release_date") == game["release_date"],
                            **{window_key: window.payload["response"]["query_summary"]["total_reviews"] if window else None,
                               window_key + "_collected_at": window.collected_at if window else None})
                if window is None:
                    game["quality_flags"].append(f"first_{days}_days_unavailable" if window_key in event["errors"] else f"first_{days}_days_incomplete")
                decision, reasons = screen_content(snapshots["store"].payload[str(appid)]["data"], [t["tag"] for t in tags])
                if decision != event["decision"] or reasons != event["content_reasons"]:
                    raise AcquisitionError("Screening decisions changed; preserve the saved collection")
                record.update(game=game, tags=tags)
            records.append(record)
    return export_progress(root, records, audit["configuration"],
                           SimpleNamespace(requests=0, cache_hits=len(records)), 0, 0,
                           audit.get("stop_reason"))


def collect_more_data(data_dir="data", *, target=10000, limit=200, seed=386,
                      mode="fresh", interval=1.5, release_start="2020-01-01",
                      release_end="2025-12-31", review_window_days=90):
    """Collect up to limit eligible games in this invocation's saved collection.

    Fresh uses a separate empty source cache when the run is first created.
    Reuse explicitly copies the November archive into that cache. Resuming
    either mode skips completed games and preserves their original timestamps.
    The fixed target counts eligible games BEFORE the content screen.
    release_start/release_end are inclusive dates within the supplied frame.
    review_window_days counts UTC days starting on each game's listed release.
    Use collect_games for a new user's collection in a separate output folder.
    """
    release_start, release_end = release_bounds(release_start, release_end)
    if isinstance(review_window_days, bool) or not isinstance(review_window_days, int) or review_window_days < 1:
        raise ValueError("review_window_days must be a positive integer")
    root = Path(data_dir)
    work = root / "collection2"
    work.mkdir(parents=True, exist_ok=True)
    if target < 1 or not 1 <= limit <= target or mode not in {"fresh", "reuse"} or interval < 1.1:
        raise ValueError("Use a positive target, 1 <= limit <= target, fresh/reuse, and interval >= 1.1")
    with collection_lock(work / "running.lock"):
        report = _collect(root, work, target, limit, seed, mode, interval,
                          release_start, release_end, review_window_days)
        # One shareable bundle; the many loose responses stay ignored locally.
        if (report["last_batch"]["network_requests"] or not (root / "source/snapshots2.zip").exists()) and any((work / "raw/store").glob("*.json")):
            import shutil
            from .pipeline import bundle_snapshots
            archive = bundle_snapshots(work, existing_archive=work / "source/snapshots.zip")
            destination = root / "source/snapshots2.zip"
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(archive["path"], destination)
            report["source_archive"] = {**archive, "path": str(destination)}
            save_json(root / "supporting/collection2.json", report)
        return report


def collect_games(frame_path, output_dir, *, target=200, limit=None, seed=386,
                  release_start="2020-01-01", release_end="2025-12-31",
                  review_window_days=90, mode="fresh", saved_archive=None,
                  interval=1.5):
    """Collect a custom sample in its own folder, or resume that same sample.

    Parameters
    ----------
    frame_path : str or Path
        Complete sampling_frame.json from build_frame. Requested release dates
        must fit its coverage. A pinned catalog is a reference, not a census.
    output_dir : str or Path
        Empty folder for a new run, or this function's existing collection.
        Work files, CSVs, audit, and source ZIP stay inside it.
    target : int
        Number of eligible paid Indie games before classroom content screening.
    limit : int or None
        Total eligible games to reach this invocation; None uses target.
        Set a small limit for a pilot, then increase it to resume.
    seed : int
        Random seed for individual candidate IDs.
    release_start, release_end : str
        Inclusive YYYY-MM-DD release dates, checked in the frame and Store.
    review_window_days : int
        Early review window length; 90 writes reviews_first_90_days.
    mode : str
        fresh starts a separate cache; reuse needs a saved_archive and keeps
        its source timestamps. Neither mode refreshes completed checkpoints.
    saved_archive : str or Path or None
        Permitted response ZIP to seed a reuse run. Missing responses are
        requested live; reuse is not an offline-only mode.
    interval : float
        Minimum seconds between requests to each host; at least 1.1.

    Returns
    -------
    dict
        Collection audit including complete, stop_reason, counts and sources.
        CSVs retain the 2 suffix, inside output_dir rather than team data/.
        Source errors stay missing; a rate limit stops and saves the run.
    """
    import shutil

    start, end = release_bounds(release_start, release_end)
    limit = target if limit is None else limit
    if not isinstance(target, int) or not isinstance(limit, int) or target < 1 or not 1 <= limit <= target:
        raise ValueError("Use a positive target and 1 <= limit <= target")
    if mode not in {"fresh", "reuse"} or interval < 1.1:
        raise ValueError("Use fresh/reuse and interval >= 1.1")
    if isinstance(review_window_days, bool) or not isinstance(review_window_days, int) or review_window_days < 1:
        raise ValueError("review_window_days must be a positive integer")
    source = Path(frame_path).resolve()
    frame = load_json(source)
    if not frame.get("complete") or not frame.get("candidates"):
        raise ValueError("Provide a complete, nonempty sampling frame")
    if start < frame.get("release_start", "2020-01-01") or end > frame.get("release_end", "2025-12-31"):
        raise ValueError("Requested dates exceed the frame; build_frame with those bounds in a separate folder first")
    ids = [c["appid"] for c in frame["candidates"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Sampling frame has duplicate app IDs")
    root = Path(output_dir).resolve()
    if (root / "final/games.csv").exists():
        raise ValueError("Choose a separate output_dir; this folder contains the original study")
    destination = root / "supporting/sampling_frame.json"
    if root.exists() and any(root.iterdir()):
        if not (root / "collection2/config.json").exists() or not destination.exists():
            raise ValueError("Use an empty output_dir; existing project files will not be overwritten")
        if destination.read_bytes() != source.read_bytes():
            raise ValueError("This run uses a different frame; choose another output_dir")
    archive = Path(saved_archive).resolve() if saved_archive else None
    if mode == "reuse" and not (root / "collection2/config.json").exists():
        if archive is None or not archive.is_file():
            raise ValueError("reuse needs saved_archive for the new run")
        with ZipFile(archive) as saved:
            saved.getinfo("MANIFEST.json")
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    if mode == "reuse" and not (root / "collection2/config.json").exists():
        (root / "source").mkdir(exist_ok=True)
        shutil.copy2(archive, root / "source/snapshots.zip")
    return collect_more_data(root, target=target, limit=limit, seed=seed,
                             mode=mode, interval=interval, release_start=start,
                             release_end=end, review_window_days=review_window_days)


def _collect(root, work, target, limit, seed, mode, interval, release_start, release_end, review_window_days):
    frame_path = root / "supporting/sampling_frame.json"
    frame = load_json(frame_path)
    if not frame.get("complete"):
        raise AcquisitionError("A complete saved sampling frame is required")
    config = {"target": target, "seed": seed, "mode": mode, "request_interval_seconds": interval,
              "release_start": release_start, "release_end": release_end, "currency": "USD",
              "frame_sha256": hashlib.sha256(frame_path.read_bytes()).hexdigest(),
              "catalog_revision": frame["catalog_revision"], "review_window_days": review_window_days}
    frame_start = frame.get("release_start", "2020-01-01")
    frame_end = frame.get("release_end", "2025-12-31")
    if release_start < frame_start or release_end > frame_end:
        raise ValueError("Requested dates exceed the saved frame; build a separate frame with those bounds first")
    window_key = f"reviews_first_{review_window_days}_days"
    config_path = work / "config.json"
    if config_path.exists():
        saved = load_json(config_path)
        if {k: v for k, v in saved.items() if k != "created_at"} != config:
            raise AcquisitionError("Collection 2 configuration changed; preserve this run instead of overwriting it")
        config = saved
    else:
        config["created_at"] = utc_now()
        save_json(config_path, config)
        if mode == "reuse":
            import shutil
            (work / "source").mkdir(exist_ok=True)
            shutil.copy2(root / "source/snapshots.zip", work / "source/snapshots.zip")
    records = read_progress(work / "progress.jsonl")
    completed = {r["appid"] for r in records}
    retained = sum(bool(r.get("game")) for r in records)
    candidates = sorted(frame["candidates"], key=lambda r: r["appid"])
    # Keep unknown reference dates for live screening. A release-date filter
    # selects games; it does not reconstruct past prices or ownership.
    candidates = [c for c in candidates if not c.get("frame_release_date")
                  or release_start <= c["frame_release_date"] <= release_end]
    random.Random(seed).shuffle(candidates)
    client = SteamClient(work / "raw", retries=1, min_interval=interval)
    started, new_games = time.monotonic(), 0
    failures = Counter()
    errors = {}
    stop_reason = None

    def fetch(source, method, appid, **kwargs):
        try:
            response = method(appid, **kwargs)
            failures[source] = 0
            return response
        except AcquisitionError as exc:
            errors[source] = {"http_status": exc.http_status, "message": str(exc)}
            # Missing tag blocks and unavailable app metadata are not an outage.
            outage = (source in {"reviews", "players", window_key}
                      or exc.http_status in {500, 502, 503, 504}
                      or "urlopen error" in str(exc) or "timed out" in str(exc))
            failures[source] = failures[source] + 1 if outage else 0
            if exc.http_status in {400, 401, 403, 429}:
                raise AcquisitionError(f"Stopped on {source} HTTP {exc.http_status}; partial progress preserved", http_status=exc.http_status) from exc
            if failures[source] >= 3:
                raise AcquisitionError(f"Stopped after three consecutive {source} failures; investigate before resuming") from exc
            return None

    def export():
        return export_progress(root, records, config, client, time.monotonic() - started, new_games, stop_reason)

    def check_review_source():
        """Check the live source, rather than trusting a cached control result."""
        old_refresh = client.refresh
        client.refresh = True
        try:
            control = client.fetch_reviews(1094520)
            if control.payload["response"]["query_summary"]["total_reviews"] <= 0:
                raise AcquisitionError("Known-positive review control returned zero; stopped for investigation")
        finally:
            client.refresh = old_refresh

    try:
        if retained < limit:
            # Known-working study game: detect an API-wide failure before sampling.
            check_review_source()
        for rank, candidate in enumerate(candidates, 1):
            if (work / "STOP").exists():
                stop_reason = "Paused by data/collection2/STOP; remove that file before resuming"
                break
            appid = candidate["appid"]
            if retained >= limit:
                break
            if appid in completed:
                continue
            errors = {}
            record = {"appid": appid, "selection_rank": rank, "checked_at": utc_now()}
            snapshots = {}
            store = fetch("store", client.fetch_store_details, appid)
            if store is None:
                record["reason"] = "store_unavailable"
            else:
                snapshots["store"] = store
                _, _, reason = clean_game(appid, snapshots, candidate,
                                          release_start=release_start, release_end=release_end)
                if reason:
                    record["reason"] = reason
                else:
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        pending = {source: pool.submit(method, appid) for source, method in (
                            ("steamspy", client.fetch_steamspy), ("reviews", client.fetch_reviews),
                            ("players", client.fetch_current_players))}
                        # Resolve through fetch so exceptions use one policy.
                        for source, future in pending.items():
                            result = fetch(source, lambda _, future=future: future.result(), appid)
                            if result is not None:
                                snapshots[source] = result
                    spy_tags = snapshots["steamspy"].payload.get("tags") if "steamspy" in snapshots else None
                    if not isinstance(spy_tags, dict) or not spy_tags:
                        response = fetch("store_tags", client.fetch_store_tags, appid)
                        if response is not None:
                            snapshots["store_tags"] = response
                    game, tags, reason = clean_game(appid, snapshots, candidate, require_indie=True,
                                                release_start=config["release_start"], release_end=config["release_end"])
                    if reason:
                        record["reason"] = reason
                    else:
                        game.update(steam_store_url=f"https://store.steampowered.com/app/{appid}/",
                                    selection_rank=rank, frame_indie_basis=candidate["indie_evidence"],
                                    frame_release_date=candidate.get("frame_release_date"),
                                    frame_store_date_match=candidate.get("frame_release_date") == game["release_date"],
                                    **{window_key: None, window_key + "_collected_at": None})
                        start = datetime.fromisoformat(game["release_date"]).replace(tzinfo=timezone.utc)
                        end = start + timedelta(days=review_window_days)
                        if end > datetime.now(timezone.utc):
                            game["quality_flags"].append(f"first_{review_window_days}_days_incomplete")
                        else:
                            window = fetch(window_key, client.fetch_reviews, appid,
                                           date_range_start=int(start.timestamp()), date_range_end=int(end.timestamp()) - 1)
                            if window is not None:
                                game[window_key] = window.payload["response"]["query_summary"]["total_reviews"]
                                game[window_key + "_collected_at"] = window.collected_at
                                snapshots[window_key] = window
                            else:
                                game["quality_flags"].append(f"first_{review_window_days}_days_unavailable")
                        if game[window_key] is not None and game["review_total"] is not None and game[window_key] > game["review_total"]:
                            raise AcquisitionError("Window reviews exceed lifetime reviews; stopped for investigation")
                        decision, reasons = screen_content(store.payload[str(appid)]["data"], [t["tag"] for t in tags])
                        record.update(game=game, tags=tags, decision=decision, content_reasons=reasons)
                        retained += 1
                        new_games += 1
            record["errors"] = dict(errors)
            record["sources"] = {k: {"path": s.path, "collected_at": s.collected_at} for k, s in snapshots.items()}
            with (work / "progress.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            records.append(record)
            if record.get("game") and new_games % 10 == 0:
                export()
                print(f"Collection 2: {retained}/{target} eligible before content screening; {len(records)} candidates checked", flush=True)
            if record.get("game") and new_games % 50 == 0:
                check_review_source()
        if retained < limit and stop_reason is None:
            stop_reason = "Candidate frame exhausted before the requested sample size"
    except (AcquisitionError, KeyboardInterrupt) as exc:
        stop_reason = str(exc) or "Interrupted; completed records preserved"
    finally:
        try:
            report = export()
        finally:
            client.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--limit", type=int, default=200, help="Stop after this many total eligible games; resume skips completed games")
    parser.add_argument("--target", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=386)
    parser.add_argument("--release-start", default="2020-01-01")
    parser.add_argument("--release-end", default="2025-12-31")
    parser.add_argument("--review-window-days", type=int, default=90)
    parser.add_argument("--frame", help="Sampling frame for a custom run; --data-dir must be a separate output folder")
    parser.add_argument("--saved-archive", help="Permitted response ZIP for a new custom reuse run")
    parser.add_argument("--mode", choices=["fresh", "reuse"], default="fresh")
    parser.add_argument("--offline", action="store_true", help="Rebuild the 2-suffixed CSVs from the saved second archive and audit")
    args = parser.parse_args()
    if args.offline:
        report = rebuild_collection2(args.data_dir)
    else:
        options = dict(target=args.target, limit=args.limit, mode=args.mode, seed=args.seed,
                       release_start=args.release_start, release_end=args.release_end,
                       review_window_days=args.review_window_days)
        report = (collect_games(args.frame, args.data_dir, saved_archive=args.saved_archive, **options)
                  if args.frame else collect_more_data(args.data_dir, **options))
    print(json.dumps({k: report[k] for k in ("retained_before_content_screen", "included_games", "complete", "stop_reason", "last_batch")}, indent=2))
    if report["stop_reason"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
