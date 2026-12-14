"""Prepare game/tag tables and export the content-screened analysis dataset."""

from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime
import json
from pathlib import Path
import re


# Conservative classroom policy: includes general mature content and graphic
# violence, as well as sexual-content descriptors. Never infer safety from age.
SFW_BLOCKED_DESCRIPTORS = frozenset({1, 2, 3, 4, 5})
SFW_BLOCKED_TAGS = frozenset({
    "sexual content", "nudity", "hentai", "nsfw", "adult only", "mature",
    "gore", "violent", "erotic", "erotica", "sexual themes",
})
SFW_TITLE_PATTERN = re.compile(
    r"\b(?:sex|sexy|sexual|hentai|porn\w*|nude|nudity|naked|nsfw|lewd|erotic\w*|"
    r"fuck\w*|shit\w*|bitch\w*|slut\w*)\b", re.I)


def screen_content(store: dict | None, tags: list[str]) -> tuple[str, list[str]]:
    """Return include/exclude/review using metadata, tags, and title text.

    This is a reproducible presentation policy, not a rating or certification.
    Missing or malformed descriptors and missing tags are held out for review.
    """
    reasons = []
    if not isinstance(store, dict):
        return "review", ["metadata_unavailable"]
    descriptors = store.get("content_descriptors")
    ids = descriptors.get("ids") if isinstance(descriptors, dict) else None
    valid_ids = isinstance(ids, list) and all(type(i) is int for i in ids)
    if valid_ids and SFW_BLOCKED_DESCRIPTORS.intersection(ids):
        reasons.append("store_mature_descriptor")
    if SFW_BLOCKED_TAGS.intersection(t.strip().casefold() for t in tags):
        reasons.append("restricted_tag")
    if SFW_TITLE_PATTERN.search(store.get("name") or ""):
        reasons.append("restricted_title")
    if reasons:
        return "exclude", reasons
    if not valid_ids or not tags or any(i not in SFW_BLOCKED_DESCRIPTORS for i in ids):
        return "review", ["content_evidence_incomplete"]
    return "include", []


def prepare_safe_tables(data_dir: str | Path = "data") -> dict:
    """Screen the frozen study offline and retain descriptive game information.

    Original study tables and snapshots remain unchanged. Audit rows contain
    IDs and reason codes only; excluded names/tags are never printed.
    """
    from .acquire import SteamClient, AcquisitionError, save_json
    root = Path(data_dir)
    def read(name):
        with (root / "supporting" / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))
    games, tags = read("study_games.csv"), read("study_game_tags.csv")
    by_id = {}
    for tag in tags:
        by_id.setdefault(tag["appid"], []).append(tag["tag"])
    client = SteamClient(root / "raw", offline=True)
    audit, included = [], set()
    try:
        for game in games:
            appid = int(game["appid"])
            try:
                snapshot = client.fetch_store_details(appid)
                store = snapshot.payload[str(appid)]["data"]
                collected_at = snapshot.collected_at
            except AcquisitionError:
                store, collected_at = None, None
            decision, reasons = screen_content(store, by_id.get(str(appid), []))
            audit.append({"appid": appid, "decision": decision,
                          "reason_codes": json.dumps(reasons), "store_collected_at": collected_at})
            if decision == "include":
                included.add(str(appid))
    finally:
        client.close()
    safe_games = [{**g, "steam_store_url": f"https://store.steampowered.com/app/{g['appid']}/"}
                  for g in games if g["appid"] in included]
    safe_tags = [t for t in tags if t["appid"] in included]
    destination = root / "final"
    destination.mkdir(parents=True, exist_ok=True)
    supporting = root / "supporting"
    # Final tables are separate from the audit of how we selected them.
    # Put the most useful identification/context columns first, without dropping
    # the measurement, source, and quality columns needed for analysis.
    context_fields = ["appid", "name", "steam_store_url", "release_date", "release_date_raw",
                      "developers", "publishers", "genres", "base_price_usd",
                      "current_price_usd", "currency"]
    game_fields = [k for k in context_fields if k == "steam_store_url" or k in games[0]]
    game_fields += [k for k in games[0] if k not in game_fields]
    tag_fields = list(tags[0]) if tags else ["appid", "tag", "votes", "tag_id", "count_kind", "source", "collected_at"]
    for path, rows, fields in (
        (destination / "games.csv", safe_games, game_fields),
        (destination / "game_tags.csv", safe_tags, tag_fields),
        (supporting / "content_audit.csv", audit, list(audit[0])),
    ):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    summary = {"policy_version": 1, "input_games": len(games), "included_games": len(safe_games),
               "tag_rows": len(safe_tags), "decision_counts": dict(Counter(a["decision"] for a in audit)),
               "reason_counts": dict(Counter(r for a in audit for r in json.loads(a["reason_codes"]))),
               "blocked_descriptor_ids": sorted(SFW_BLOCKED_DESCRIPTORS),
               "names_anonymized": False, "network_requests": client.requests,
               "scope": "Content-screened subset of the original sample; no replacement games.",
               "limitation": "Automated metadata screening is not a guarantee of suitability. Original research inputs may contain mature labels; use only analysis exports for presentation."}
    save_json(supporting / "content_summary.json", summary)
    # Carry the original definitions forward, but describe the exported columns.
    original_dictionary = json.loads((supporting / "data_dictionary.json").read_text(encoding="utf-8"))
    definitions = dict(original_dictionary["fields"])
    definitions["name"] = "Steam Store game title recorded at the original collection time"
    definitions["steam_store_url"] = "Store-page link derived from appid; not a separate API observation"
    for source in ("store", "steamspy", "reviews", "players"):
        definitions[f"{source}_status"] = "ok or unavailable; a failed request is not a zero measurement"
        definitions[f"{source}_collected_at"] = "Original source collection timestamp, including UTC offset"
    columns = set(game_fields + tag_fields)
    dictionary = {
        "unit_of_observation": {"games.csv": "one content-screened game (appid)",
                                "game_tags.csv": "one returned tag per included game (appid, tag)"},
        "encoding": original_dictionary["encoding"],
        "columns_by_file": {"games.csv": game_fields, "game_tags.csv": tag_fields},
        "fields": {key: value for key, value in definitions.items() if key in columns},
        "preparation": "Content-screened subset of the original 1,000-game study; all returned tags kept; original game titles, developers, publishers, and release dates retained. Store links are derived from appid.",
        "screening_audit": "../supporting/content_audit.csv",
    }
    save_json(destination / "data_dictionary.json", dictionary)
    return summary


def nonnegative_int(value):
    """Parse an API count without turning absent/invalid values into zero."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def parse_owner_range(value: str | None) -> tuple[int | None, int | None]:
    """Preserve interval bounds, including a true lower bound of zero."""
    if not isinstance(value, str):
        return None, None
    number = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
    match = re.fullmatch(rf"\s*({number})\s*\.\.\s*({number})\s*", value)
    if not match:
        return None, None
    low, high = (int(v.replace(",", "")) for v in match.groups())
    return (low, high) if 0 <= low <= high else (None, None)


def parse_release_date(value: str | None) -> str | None:
    """Parse day-level English Store dates; ambiguous dates stay missing."""
    for fmt in ("%b %d, %Y", "%d %b, %Y", "%d %b %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value or "", fmt).date().isoformat()
        except ValueError:
            pass
    return None


def release_bounds(start: str, end: str) -> tuple[str, str]:
    """Validate inclusive YYYY-MM-DD bounds before collecting or writing files."""
    from datetime import date

    for value in (start, end):
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("Release bounds must use YYYY-MM-DD")
    if start > end:
        raise ValueError("release_start must be on or before release_end")
    return start, end


def clean_game(appid: int, snapshots: dict, candidate: dict,
               *, require_indie: bool = False, release_start: str = "2020-01-01",
               release_end: str = "2025-12-31") -> tuple[dict, list[dict], str | None]:
    """Flatten one app-ID join and all its tags; return an eligibility reason.

    ``require_indie=False`` permits preliminary metadata screening before other calls.
    Source timestamps remain separate. Playtime zeros are preserved but flagged
    as uncertain; unavailable source responses remain missing.
    Release bounds are inclusive ISO dates; defaults preserve the team's study.
    """
    release_start, release_end = release_bounds(release_start, release_end)
    store_snapshot = snapshots["store"]
    store = store_snapshot.payload[str(appid)]["data"]
    release_raw = store.get("release_date", {}).get("date")
    release = parse_release_date(release_raw)
    if store.get("type") != "game":
        return {}, [], "not_a_game"
    if store.get("release_date", {}).get("coming_soon") is True:
        return {}, [], "unreleased"
    if release is None:
        return {}, [], "unparseable_release_date"
    if not release_start <= release <= release_end:
        reason = "outside_2020_2025" if (release_start, release_end) == ("2020-01-01", "2025-12-31") else "outside_release_window"
        return {}, [], reason
    if store.get("is_free") is True:
        return {}, [], "free_to_play"
    price = store.get("price_overview") or {}
    initial = nonnegative_int(price.get("initial"))
    final = nonnegative_int(price.get("final"))
    if initial is None or final is None:
        return {}, [], "unknown_price"
    if initial == 0:
        return {}, [], "zero_base_price"
    if price.get("currency") != "USD":
        return {}, [], "non_usd_price"
    spy = snapshots["steamspy"].payload if "steamspy" in snapshots else {}
    raw_tags = spy.get("tags")
    tag_map = raw_tags if isinstance(raw_tags, dict) else {}
    tag_source = "steamspy" if tag_map else None
    tag_ids = {}
    if not tag_map and "store_tags" in snapshots:
        store_tags = snapshots["store_tags"].payload["tags"]
        tag_map = {t["name"]: t.get("count") for t in store_tags}
        tag_ids = {t["name"]: t["tagid"] for t in store_tags}
        tag_source = "steam_store"
    genres = [g.get("description") for g in store.get("genres", []) if g.get("description")]
    developers = store.get("developers") or []
    publishers = store.get("publishers") or []
    if "Indie" in tag_map:
        indie_basis = f"{tag_source}_community_tag"
    elif candidate.get("indie_evidence") in {"steam_search_Indie_tag_492", "steamspy_tag_Indie", "catalog_snapshot_Indie_tag"}:
        indie_basis = candidate["indie_evidence"]
    elif candidate.get("indie_evidence") == "catalog_snapshot_genre_fallback" and "Indie" in genres:
        indie_basis = "store_genre_fallback_reference_tags_missing"
    elif not tag_map and "Indie" in genres:
        indie_basis = "store_genre_fallback_missing_community_tags"
    else:
        indie_basis = None
    if require_indie and indie_basis is None:
        return {}, [], "indie_not_verified"
    summary = (snapshots["reviews"].payload.get("response", {}).get("query_summary", {})
               if "reviews" in snapshots else {})
    players = (snapshots["players"].payload.get("response", {}) if "players" in snapshots else {})
    positive = nonnegative_int(summary.get("total_positive"))
    negative = nonnegative_int(summary.get("total_negative"))
    total = nonnegative_int(summary.get("total_reviews"))
    low, high = parse_owner_range(spy.get("owners"))
    collected_day = datetime.fromisoformat(store_snapshot.collected_at).date()
    flags = []
    for source in ("steamspy", "reviews", "players"):
        if source not in snapshots:
            flags.append(f"{source}_unavailable")
    if not tag_map:
        flags.append("community_tags_unavailable")
    if tag_source == "steam_store":
        flags.append("store_tags_fallback_used")
    if low is None:
        flags.append("owner_range_unavailable_or_invalid")
    if any(spy.get(k) == 0 for k in ("average_forever", "average_2weeks", "median_forever", "median_2weeks")):
        flags.append("zero_playtime_may_mean_insufficient_data")
    row = {
        "appid": appid, "name": store.get("name"), "product_type": store.get("type"),
        "release_date_raw": release_raw, "release_date": release,
        "release_date_parse_failed": release is None,
        "days_since_release": (collected_day - datetime.fromisoformat(release).date()).days,
        "is_free": store.get("is_free"), "currency": price.get("currency"),
        "base_price_usd": initial / 100, "current_price_usd": final / 100,
        "discount_percent": nonnegative_int(price.get("discount_percent")),
        "developers": developers, "publishers": publishers,
        "genres": genres, "indie_basis": indie_basis,
        "self_published_name_match": (
            {v.strip().casefold() for v in developers} == {v.strip().casefold() for v in publishers}
            if developers and publishers else None),
        "owners_raw": spy.get("owners"), "owners_lower": low, "owners_upper": high,
        "review_positive": positive, "review_negative": negative, "review_total": total,
        "review_positive_fraction": positive / total if positive is not None and total else None,
        "players_current": nonnegative_int(players.get("player_count")),
        "steamspy_ccu_yesterday_peak": nonnegative_int(spy.get("ccu")),
        "average_playtime_lifetime_minutes": nonnegative_int(spy.get("average_forever")),
        "median_playtime_lifetime_minutes": nonnegative_int(spy.get("median_forever")),
        "average_playtime_2weeks_minutes": nonnegative_int(spy.get("average_2weeks")),
        "median_playtime_2weeks_minutes": nonnegative_int(spy.get("median_2weeks")),
        "tag_count": len(tag_map), "tag_source": tag_source, "quality_flags": flags,
        "store_tags_status": "ok" if "store_tags" in snapshots else "not_needed" if isinstance(raw_tags, dict) and raw_tags else "unavailable",
        "store_tags_collected_at": snapshots["store_tags"].collected_at if "store_tags" in snapshots else None,
    }
    for source in ("store", "steamspy", "reviews", "players"):
        row[f"{source}_status"] = "ok" if source in snapshots else "unavailable"
        row[f"{source}_collected_at"] = snapshots[source].collected_at if source in snapshots else None
    tags = [{"appid": appid, "tag": tag, "votes": nonnegative_int(votes),
             "tag_id": tag_ids.get(tag), "count_kind": "store_tag_count" if tag_source == "steam_store" else "steamspy_votes",
             "source": tag_source, "collected_at": snapshots["store_tags" if tag_source == "steam_store" else "steamspy"].collected_at}
            for tag, votes in tag_map.items()]
    return row, tags, None


def validate_tables(games: list[dict], tags: list[dict]) -> dict:
    """Check join cardinality, counts, denominators, prices, and retained tags."""
    errors = []
    ids = [g["appid"] for g in games]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate game appids")
    pairs = [(t["appid"], t["tag"]) for t in tags]
    if len(pairs) != len(set(pairs)):
        errors.append("Duplicate appid/tag pairs")
    if any(t["appid"] not in set(ids) for t in tags):
        errors.append("Unmatched tags")
    tag_counts = Counter(t["appid"] for t in tags)
    for g in games:
        appid = g["appid"]
        if tag_counts[appid] != g["tag_count"]:
            errors.append(f"{appid}: tags were lost or duplicated")
        counts = [g[k] for k in ("review_positive", "review_negative", "review_total")]
        if all(v is not None for v in counts) and counts[0] + counts[1] != counts[2]:
            errors.append(f"{appid}: review counts do not sum")
        if g["reviews_status"] == "ok" and any(v is None for v in counts):
            errors.append(f"{appid}: successful review response lacks valid counts")
        if g["players_status"] == "ok" and g["players_current"] is None:
            errors.append(f"{appid}: successful players response lacks valid count")
        if not 0 <= g["current_price_usd"] <= g["base_price_usd"]:
            errors.append(f"{appid}: invalid price ordering")
        if g["days_since_release"] < 0:
            errors.append(f"{appid}: future release date")
    if not games:
        errors.append("No eligible games collected")
    return {"errors": errors, "game_rows": len(games), "tag_rows": len(tags),
            "distinct_tags": len({t["tag"] for t in tags}),
            "games_with_tags": sum(g["tag_count"] > 0 for g in games),
            "release_year_counts": dict(Counter(g["release_date"][:4] for g in games)),
            "release_month_counts": dict(Counter(g["release_date"][:7] for g in games)),
            "distinct_developer_labels": len({name.strip().casefold() for g in games for name in g["developers"] if name.strip()}),
            "distinct_publisher_labels": len({name.strip().casefold() for g in games for name in g["publishers"] if name.strip()}),
            "owner_range_counts": dict(Counter(g["owners_raw"] for g in games)),
            "zero_counts": {k: sum(g[k] == 0 for g in games) for k in (
                "review_total", "players_current", "average_playtime_2weeks_minutes",
                "median_playtime_2weeks_minutes")},
            "missing_by_column": {k: sum(g.get(k) is None for g in games) for k in games[0]} if games else {},
            "quality_flag_counts": dict(Counter(f for g in games for f in g["quality_flags"]))}


def write_tables(folder: Path, games: list[dict], tags: list[dict], *, prefix: str = "pilot") -> None:
    """Write UTF-8 CSVs; missing numbers are blank, lists are JSON arrays."""
    folder.mkdir(parents=True, exist_ok=True)
    for filename, rows, default_fields in (
        (f"{prefix}_games.csv", games, ["appid"]),
        (f"{prefix}_game_tags.csv", tags, ["appid", "tag", "votes", "source", "collected_at"]),
    ):
        with (folder / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else default_fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                                 for k, v in row.items()})
    dictionary = {
        "unit_of_observation": {f"{prefix}_games.csv": "one eligible game (appid)",
                                f"{prefix}_game_tags.csv": "one returned tag per game (appid, tag)"},
        "encoding": "UTF-8; missing values are blank; list columns contain JSON arrays",
        "fields": {
            "appid": "Steam application ID; join key, not game title",
            "release_date_raw": "Original English Steam Store date; retained for auditing",
            "release_date": "Parsed Store release date, ISO YYYY-MM-DD; not necessarily Early Access start",
            "days_since_release": "Calendar days between Store snapshot UTC date and parsed release date",
            "base_price_usd": "Current undiscounted US Store price, not historical launch price",
            "current_price_usd": "Current discounted US Store price; zero can mean a temporary giveaway",
            "indie_basis": "Community-tag evidence; Store-genre fallback is explicitly labeled",
            "developers": "JSON array of Store developer names",
            "publishers": "JSON array of Store publisher names",
            "genres": "JSON array of Store genre labels; distinct from user tags",
            "self_published_name_match": "Normalized developer/publisher name sets match; blank when either is absent; not proof of independence",
            "owners_raw": "Original SteamSpy ownership interval, not units sold or revenue",
            "owners_lower": "Lower ownership bound; never replace with an assumed exact midpoint",
            "owners_upper": "Upper ownership bound; uncertain and potentially stale during source recovery",
            "review_positive": "Positive review count under manifest's fixed filters",
            "review_negative": "Negative review count under the same filters",
            "review_total": "All-language Steam-purchase reviews, off-topic activity filtered, all review polarities",
            "review_positive_fraction": "Positive/total; blank for zero reviews, not zero satisfaction",
            "players_current": "Online concurrent players at players_collected_at, not unique players or retention",
            "steamspy_ccu_yesterday_peak": "SteamSpy documentation: yesterday's peak CCU; not all-time peak; freshness unverified",
            "average_playtime_lifetime_minutes": "SteamSpy average_forever; zero can indicate insufficient data",
            "median_playtime_lifetime_minutes": "SteamSpy median_forever; zero can indicate insufficient data",
            "average_playtime_2weeks_minutes": "SteamSpy average_2weeks; zero can indicate insufficient data",
            "median_playtime_2weeks_minutes": "SteamSpy median_2weeks; zero can indicate insufficient data",
            "tag_count": "All tags from the available source are retained; Store fallback is used when SteamSpy tags are absent; coverage is not guaranteed exhaustive",
            "tag_source": "steamspy, steam_store (fallback when Spy tags are absent), or missing",
            "store_tags_status": "ok, not_needed, or unavailable; fallback never fabricates tags",
            "store_tags_collected_at": "UTC timestamp of Store-tag fallback response, if used",
            "quality_flags": "JSON array of explicit missingness/measurement concerns",
            "tag": "Exact returned community-tag label; no frequency filtering",
            "votes": "Source-reported tag count/weight, not verified unique voters; see count_kind",
            "tag_id": "Steam tag ID for Store fallback tags; absent from the SteamSpy response",
            "count_kind": "steamspy_votes or store_tag_count; not assumed numerically interchangeable",
            "collected_at": "UTC ISO timestamp of original tag response",
            "name": "Steam Store game title", "product_type": "Steam product type; retained rows are games",
            "is_free": "Store free-to-play flag", "currency": "Price currency; main cohort requires USD",
            "discount_percent": "Current Store discount percentage",
            "release_date_parse_failed": "Whether date parsing failed; such candidates are audited as exclusions",
            "source": "Tag provider name",
            "selection_rank": "Position in the frozen random permutation, before eligibility screening",
            "search_release_date": "Parsed listed release date used to define the searchable sampling frame",
            "search_store_date_match": "Search-listed and Store metadata release dates agree",
            "frame_release_date": "Listed release date in the pinned reference catalog used for sampling",
            "frame_store_date_match": "Reference-catalog and current Store release dates agree",
            "frame_indie_basis": "Indie community tag or explicitly labeled missing-tag genre fallback in the pinned reference catalog",
        },
    }
    for source in ("store", "steamspy", "reviews", "players"):
        dictionary["fields"][f"{source}_status"] = "ok or unavailable; unavailable is not a zero observation"
        dictionary["fields"][f"{source}_collected_at"] = "Original UTC response timestamp; unchanged by offline replay"
    (folder / "data_dictionary.json").write_text(json.dumps(dictionary, indent=2) + "\n", encoding="utf-8")
