"""Offline tests use synthetic API fixtures, never synthetic study observations."""

from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from stat386_final_project.acquire import (
    AcquisitionError, SearchResults, Snapshot, SteamClient, discover_candidates,
)
from stat386_final_project.clean import clean_game, parse_owner_range, parse_release_date, validate_tables


def fixture():
    timestamp = "2026-11-21T18:00:00+00:00"
    store = {"42": {"success": True, "data": {
        "steam_appid": 42, "name": "Synthetic test game", "type": "game", "is_free": False,
        "release_date": {"date": "Jan 2, 2023", "coming_soon": False},
        "price_overview": {"currency": "USD", "initial": 999, "final": 0, "discount_percent": 100},
        "genres": [{"description": "Indie"}], "developers": ["Team"], "publishers": ["Team"],
    }}}
    return {
        "store": Snapshot(store, timestamp, "test/store"),
        "steamspy": Snapshot({"appid": 42, "owners": "0 .. 20,000", "ccu": 0,
                              "tags": {"Indie": 5, **{f"Tag {n}": n for n in range(30)}},
                              "average_forever": 0}, timestamp, "test/spy"),
        "reviews": Snapshot({"response": {"query_summary": {
            "total_positive": 0, "total_negative": 0, "total_reviews": 0,
        }}}, timestamp, "test/reviews"),
        "players": Snapshot({"response": {"result": 1, "player_count": 0}}, timestamp, "test/players"),
    }


class CleaningTests(unittest.TestCase):
    def test_store_fallback_keeps_every_tag_and_labels_its_origin(self):
        snapshots = fixture()
        snapshots["steamspy"].payload["tags"] = {}
        snapshots["store_tags"] = Snapshot({"appid": 42, "tags": [
            {"tagid": i + 1, "name": f"Store tag {i}", "count": i} for i in range(35)]},
            "2026-11-21T18:05:00+00:00", "synthetic")
        game, tags, reason = clean_game(42, snapshots, {"indie_evidence": "catalog_snapshot_genre_fallback"}, require_indie=True)
        self.assertIsNone(reason)
        self.assertEqual(len(tags), 35)
        self.assertEqual(game["tag_source"], "steam_store")
        self.assertTrue(all(t["source"] == "steam_store" for t in tags))
        self.assertIn("store_tags_fallback_used", game["quality_flags"])
        self.assertNotIn("community_tags_unavailable", game["quality_flags"])

    def test_owner_intervals_not_midpoints(self):
        self.assertEqual(parse_owner_range("20,000 .. 50,000"), (20000, 50000))
        for value in (None, "", "50000", "20 .. 10", "unknown", "1,,0 .. 20"):
            self.assertEqual(parse_owner_range(value), (None, None))

    def test_date_ambiguity_is_not_guessed(self):
        self.assertEqual(parse_release_date("2 Jan, 2023"), "2023-01-02")
        self.assertIsNone(parse_release_date("2023"))
        self.assertIsNone(parse_release_date("Coming soon"))

    def test_all_tags_and_real_zeros_survive(self):
        game, tags, reason = clean_game(42, fixture(), {}, require_indie=True)
        self.assertIsNone(reason)
        self.assertEqual(len(tags), 31)
        self.assertEqual(game["review_total"], 0)
        self.assertIsNone(game["review_positive_fraction"])
        self.assertEqual(game["players_current"], 0)
        self.assertEqual(game["owners_lower"], 0)
        self.assertEqual(game["current_price_usd"], 0)
        self.assertEqual(validate_tables([game], tags)["errors"], [])

    def test_unavailable_is_not_zero_and_genre_fallback_is_visible(self):
        snapshots = {"store": fixture()["store"]}
        game, tags, reason = clean_game(42, snapshots, {}, require_indie=True)
        self.assertIsNone(reason)
        self.assertEqual(game["indie_basis"], "store_genre_fallback_missing_community_tags")
        self.assertIsNone(game["players_current"])
        self.assertIsNone(game["review_total"])
        self.assertEqual(tags, [])

    def test_ineligible_metadata_is_audited(self):
        cases = [("type", "dlc", "not_a_game"), ("is_free", True, "free_to_play")]
        for field, value, reason in cases:
            snapshots = fixture()
            snapshots["store"].payload["42"]["data"][field] = value
            self.assertEqual(clean_game(42, snapshots, {})[2], reason)
        snapshots = fixture()
        snapshots["store"].payload["42"]["data"]["release_date"]["date"] = "Jan 2, 2026"
        self.assertEqual(clean_game(42, snapshots, {})[2], "outside_2020_2025")

    def test_validation_catches_bad_joins_and_counts(self):
        game, tags, _ = clean_game(42, fixture(), {})
        game["review_total"] = 5
        errors = validate_tables([game, deepcopy(game)], tags + [tags[0], {**tags[0], "appid": 9}])["errors"]
        self.assertTrue(any("Duplicate game" in e for e in errors))
        self.assertTrue(any("Duplicate appid/tag" in e for e in errors))
        self.assertIn("Unmatched tags", errors)
        self.assertTrue(any("do not sum" in e for e in errors))


class AcquisitionTests(unittest.TestCase):
    def test_permission_denial_is_not_retried_as_a_network_timeout(self):
        denied = HTTPError("https://example.invalid/api", 403, "Forbidden", {}, io.BytesIO(b"denied"))
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.acquire.urlopen", side_effect=denied) as fetch:
            with self.assertRaises(AcquisitionError) as caught:
                SteamClient(directory).get("test", "https://example.invalid/api")
            self.assertEqual(caught.exception.http_status, 403)
            self.assertEqual(fetch.call_count, 1)

    def test_store_tag_json_is_parsed_without_executing_scripts(self):
        tags = [{"name": "Indie", "tagid": 492, "count": 4}, {"name": "Rare tag", "tagid": 99, "count": 0}]
        html = '<script>InitAppTagModal(42, ' + json.dumps(tags) + ', {});</script><div>private reviewer name</div>'
        response = io.BytesIO(html.encode())
        response.status = 200
        response.headers = {"Content-Type": "text/html"}
        with tempfile.TemporaryDirectory() as directory:
            client = SteamClient(Path(directory) / "raw")
            with patch("stat386_final_project.acquire.urlopen", return_value=response):
                snapshot = client.fetch_store_tags(42)
            self.assertEqual(snapshot.payload["tags"], tags)
            self.assertNotIn("private reviewer name", Path(snapshot.path).read_text())
            for raw in (Path(directory) / "raw/store_tags").glob("*.gz"):
                raw.unlink()
            with patch("stat386_final_project.acquire.urlopen") as fetch:
                replay = SteamClient(Path(directory) / "raw", offline=True).fetch_store_tags(42)
                self.assertEqual(replay.payload, snapshot.payload)
                fetch.assert_not_called()

    def test_same_host_requests_remain_serial_with_workers(self):
        counts = {"active": 0, "maximum": 0}
        guard = threading.Lock()

        @contextmanager
        def opener(*args, **kwargs):
            with guard:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            time.sleep(0.02)
            try:
                yield SimpleNamespace(read=lambda: b'{"ok":true}', status=200, headers={})
            finally:
                with guard:
                    counts["active"] -= 1

        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.acquire.urlopen", opener):
            client = SteamClient(directory)
            with ThreadPoolExecutor(max_workers=3) as pool:
                results = [pool.submit(client.get, "test", "https://example.invalid/api", {"id": i}, interval=0) for i in range(3)]
                self.assertTrue(all(result.result().payload["ok"] for result in results))
            self.assertEqual(counts["maximum"], 1)
            self.assertEqual(client.requests, 3)

    def test_reviews_use_current_api_and_share_only_exact_totals(self):
        response = io.BytesIO(json.dumps({"response": {
            "query_summary": {"total_reviews": 0, "total_positive": 0, "total_negative": 0},
            "reviews": [{"author": {"steamid": "synthetic-private-id"}, "review": "test"}],
        }}).encode())
        response.status = 200
        response.headers = {"Content-Type": "application/json"}
        with tempfile.TemporaryDirectory() as directory:
            client = SteamClient(Path(directory) / "raw")
            with patch("stat386_final_project.acquire.urlopen", return_value=response) as fetch:
                snapshot = client.fetch_reviews(42)
                url = fetch.call_args.args[0].full_url
                self.assertIn("IUserReviewsService/GetAppReviews/v1/", url)
                from urllib.parse import parse_qs, urlparse
                inputs = json.loads(parse_qs(urlparse(url).query)["input_json"][0])
                self.assertEqual(inputs["languages"], ["all"])
                self.assertEqual(inputs["purchase_type"], 0)
                self.assertTrue(inputs["filter_offtopic_activity"])
            saved = Path(snapshot.path).read_text(encoding="utf-8")
            self.assertNotIn("synthetic-private-id", saved)
            self.assertEqual(snapshot.payload["response"]["query_summary"]["total_reviews"], 0)
            # A public checkout can replay from projections without raw reviews.
            for raw_file in (Path(directory) / "raw" / "reviews").glob("*.json"):
                raw_file.unlink()
            with patch("stat386_final_project.acquire.urlopen") as fetch:
                replay = SteamClient(Path(directory) / "raw", offline=True).fetch_reviews(42)
                self.assertEqual(replay.payload, snapshot.payload)
                self.assertEqual(replay.collected_at, snapshot.collected_at)
                fetch.assert_not_called()

    def test_html_error_is_saved_and_never_treated_as_json_data(self):
        response = io.BytesIO(b"<html>Unavailable</html>")
        response.status = 200
        response.headers = {"Content-Type": "text/html"}
        with tempfile.TemporaryDirectory() as directory:
            with patch("stat386_final_project.acquire.urlopen", return_value=response):
                with self.assertRaises(AcquisitionError):
                    SteamClient(directory).get("store", "https://example.invalid/api")
            failures = list((Path(directory) / "failures").glob("*.json"))
            self.assertEqual(len(failures), 1)
            self.assertIn("Unavailable", failures[0].read_text())
            self.assertEqual(list((Path(directory) / "store").glob("*.json")), [])

    def test_offline_missing_cache_never_uses_network(self):
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.acquire.urlopen") as fetch:
            with self.assertRaises(AcquisitionError):
                SteamClient(directory, offline=True).fetch_steamspy(42)
            fetch.assert_not_called()

    def test_cache_preserves_original_timestamp(self):
        from hashlib import sha256
        from urllib.parse import urlencode
        from stat386_final_project.acquire import SPY_URL
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "steamspy"
            folder.mkdir()
            url = SPY_URL + "?" + urlencode(sorted({"request": "appdetails", "appid": 42}.items()))
            digest = sha256(url.encode()).hexdigest()[:20]
            (folder / f"{digest}-test.json").write_text(json.dumps({
                "collected_at": "2020-01-01T00:00:00+00:00", "payload": {"appid": 42},
            }), encoding="utf-8")
            client = SteamClient(directory, offline=True)
            self.assertEqual(client.fetch_steamspy(42).collected_at, "2020-01-01T00:00:00+00:00")
            self.assertEqual(client.requests, 0)

    def test_hidden_steamspy_response_is_not_accepted(self):
        client = SteamClient("unused")
        with patch.object(client, "get", return_value=Snapshot({"appid": 999999}, "", "")):
            with self.assertRaises(AcquisitionError):
                client.fetch_steamspy(42)

    def test_search_parser_ignores_bundles_and_decodes_names(self):
        parser = SearchResults()
        parser.feed('<a class="search_result_row" data-ds-appid="42"><span class="title">A &amp; B</span></a>'
                    '<a class="search_result_row" data-ds-appid="1,2"><span class="title">Bundle</span></a>')
        self.assertEqual(parser.records, [{"appid": 42, "name": "A & B"}])

    def test_empty_listings_fall_back_without_sampling_top_owners(self):
        class FakeClient:
            def get(self, source, url, params):
                if source == "steamspy_listing":
                    payload = {}
                elif source == "steamspy_catalog":
                    payload = {"999": {"appid": 999, "name": "Popular game"}}
                else:
                    payload = {"success": 1, "total_count": 1,
                               "results_html": '<a class="search_result_row" data-ds-appid="42"><span class="title">Test</span></a>'}
                return Snapshot(payload, "2026-11-21T00:00:00+00:00", source)
        candidates, diagnostics = discover_candidates(FakeClient(), search_pages=1)
        self.assertEqual([c["appid"] for c in candidates], [42])
        self.assertFalse(diagnostics["bulk_probe"]["used_for_sampling"])


if __name__ == "__main__":
    unittest.main()
