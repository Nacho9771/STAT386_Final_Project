"""Version-2 collection uses synthetic games; tests never call live APIs."""

from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from stat386_final_project.acquire import AcquisitionError, Snapshot, SteamClient, save_json
from stat386_final_project.collect2 import collect_games, collect_more_data, read_progress, rebuild_collection2
from test_acquisition import fixture


class FakeClient:
    calls = []
    fail_window = False
    blocked = False

    def __init__(self, *args, **kwargs):
        self.requests = self.cache_hits = 0
        self.refresh = False
        self.raw = Path(args[0])

    def result(self, appid, source, window=False):
        self.calls.append((appid, source))
        self.requests += 1
        snapshots = deepcopy(fixture())
        game = snapshots["store"].payload.pop("42")
        game["data"].update(steam_appid=appid, content_descriptors={"ids": []})
        snapshots["store"].payload[str(appid)] = game
        snapshots["steamspy"].payload["appid"] = appid
        snapshots["reviews"].payload["response"]["query_summary"].update(
            total_positive=8, total_negative=2, total_reviews=10)
        if window:
            snapshots["reviews"].payload["response"]["query_summary"].update(
                total_positive=2, total_negative=1, total_reviews=3)
        response = snapshots[source]
        folder = self.raw.parent / "source_summaries/reviews" if source == "reviews" else self.raw / source
        path = folder / f"{appid}-{'window' if window else 'all'}.json"
        save_json(path, {"source": source, "url": "https://example.invalid", "params": {},
                         "collected_at": response.collected_at, "payload": response.payload})
        return Snapshot(response.payload, response.collected_at, str(path))

    def fetch_store_details(self, appid):
        return self.result(appid, "store")

    def fetch_steamspy(self, appid):
        return self.result(appid, "steamspy")

    def fetch_current_players(self, appid):
        if self.blocked:
            raise AcquisitionError("synthetic rate limit", http_status=429)
        return self.result(appid, "players")

    def fetch_reviews(self, appid, **kwargs):
        if kwargs:
            if self.fail_window:
                raise AcquisitionError("synthetic server error", http_status=500)
            return self.result(appid, "reviews", window=True)
        return self.result(appid, "reviews")

    def close(self):
        pass


class CollectionTests(unittest.TestCase):
    def setUp(self):
        FakeClient.calls = []
        FakeClient.fail_window = FakeClient.blocked = False

    def setup_data(self, root):
        source = fixture()
        from stat386_final_project.clean import clean_game
        row, tags, _ = clean_game(42, source, {})
        row.update(steam_store_url="https://store.steampowered.com/app/42/", selection_rank=1,
                   frame_indie_basis="catalog_snapshot_Indie_tag", frame_release_date="2023-01-02",
                   frame_store_date_match=True)
        save_json(root / "final/data_dictionary.json", {
            "columns_by_file": {"games.csv": list(row), "game_tags.csv": list(tags[0])},
            "fields": {}, "encoding": "UTF-8"})
        (root / "final/games.csv").write_bytes(b"ORIGINAL DATA MUST STAY UNCHANGED")
        save_json(root / "supporting/sampling_frame.json", {
            "complete": True, "catalog_revision": "synthetic",
            "candidates": [{"appid": n, "name": "Synthetic", "indie_evidence": "catalog_snapshot_Indie_tag",
                            "frame_release_date": "2023-01-02"} for n in (1, 2, 3)]})

    def test_resume_skips_completed_games_and_keeps_originals(self):
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.collect2.SteamClient", FakeClient):
            root = Path(directory)
            self.setup_data(root)
            result = collect_more_data(root, target=2, limit=1)
            self.assertFalse(result["complete"])
            first = result["audit"][0]["appid"]
            FakeClient.calls = []
            result = collect_more_data(root, target=2, limit=2)
            self.assertTrue(result["complete"])
            self.assertFalse(any(appid == first for appid, _ in FakeClient.calls))
            with (root / "final/games2.csv").open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["players_current"], "0")
            self.assertEqual(rows[0]["reviews_first_90_days"], "3")
            from stat386_final_project import load_final_data
            loaded, loaded_tags = load_final_data(root, version=2)
            self.assertEqual(len(loaded), 2)
            self.assertTrue(loaded_tags["appid"].isin(loaded["appid"]).all())
            self.assertEqual((root / "final/games.csv").read_bytes(), b"ORIGINAL DATA MUST STAY UNCHANGED")
            before = {name: (root / "final" / name).read_bytes() for name in ("games2.csv", "game_tags2.csv")}
            # Simulate a new checkout: only shared files, no private resume journal/cache.
            import shutil
            with tempfile.TemporaryDirectory() as clean_directory:
                clean = Path(clean_directory)
                for file in ("source/snapshots2.zip", "supporting/collection2.json",
                             "supporting/sampling_frame.json", "final/data_dictionary.json"):
                    (clean / file).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(root / file, clean / file)
                with patch("stat386_final_project.acquire.urlopen", side_effect=AssertionError("No network allowed")):
                    replay = rebuild_collection2(clean)
                self.assertEqual(replay["last_batch"]["network_requests"], 0)
                for name, body in before.items():
                    self.assertEqual((clean / "final" / name).read_bytes(), body)
            with self.assertRaises(AcquisitionError):
                collect_more_data(root, target=3, limit=2)

    def test_failed_window_is_blank_with_a_flag_not_zero(self):
        FakeClient.fail_window = True
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.collect2.SteamClient", FakeClient):
            root = Path(directory)
            self.setup_data(root)
            report = collect_more_data(root, target=1, limit=1)
            self.assertEqual(report["source_failures"], {"reviews_first_90_days": 1})
            with (root / "final/games2.csv").open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["reviews_first_90_days"], "")
            self.assertIn("first_90_days_unavailable", row["quality_flags"])

    def test_custom_folder_window_and_offline_replay_without_original_dictionary(self):
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.collect2.SteamClient", FakeClient):
            root = Path(directory)
            self.setup_data(root)
            frame = root / "supporting/sampling_frame.json"
            output = root / "custom"
            report = collect_games(frame, output, target=2, limit=1,
                                   release_start="2023-01-01", release_end="2023-12-31",
                                   review_window_days=30, seed=7)
            self.assertEqual(report["configuration"]["seed"], 7)
            self.assertFalse((output / "final/data_dictionary.json").exists())
            before = (output / "final/games2.csv").read_bytes()
            self.assertIn(b"reviews_first_30_days", before)
            replay = rebuild_collection2(output)
            self.assertEqual(replay["last_batch"]["network_requests"], 0)
            self.assertEqual((output / "final/games2.csv").read_bytes(), before)
            with self.assertRaises(AcquisitionError):
                collect_games(frame, output, target=2, limit=2, seed=8,
                              release_start="2023-01-01", release_end="2023-12-31", review_window_days=30)
            report = collect_games(frame, output, target=2, limit=2, seed=7,
                                   release_start="2023-01-01", release_end="2023-12-31", review_window_days=30)
            self.assertTrue(report["complete"])
            self.assertEqual((root / "final/games.csv").read_bytes(), b"ORIGINAL DATA MUST STAY UNCHANGED")

    def test_custom_dates_filter_frame_and_live_store(self):
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.collect2.SteamClient", FakeClient):
            root = Path(directory)
            self.setup_data(root)
            frame_path = root / "supporting/sampling_frame.json"
            frame = json.loads(frame_path.read_text())
            frame["candidates"][0]["frame_release_date"] = "2022-01-01"
            frame["candidates"][1]["frame_release_date"] = None
            save_json(frame_path, frame)
            report = collect_games(frame_path, root / "custom", target=3,
                                   release_start="2023-02-01", release_end="2023-12-31")
            # ID 1 is filtered using the frame. The other two fail the live
            # January release-date check, including the unknown reference date.
            self.assertEqual(report["attempted"], 1)
            self.assertEqual(report["exclusions"], {"outside_release_window": 1})
            self.assertEqual(report["retained_before_content_screen"], 0)
            self.assertIn("exhausted", report["stop_reason"])
            self.assertFalse(any(appid == 1 for appid, _ in FakeClient.calls))

    def test_invalid_custom_requests_do_not_overwrite_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.setup_data(root)
            frame = root / "supporting/sampling_frame.json"
            for options in ({"release_start": "2024-01-01", "release_end": "2023-01-01"},
                            {"review_window_days": 0}, {"release_start": "2019-01-01"},
                            {"mode": "reuse"}, {"target": 0}):
                with self.assertRaises(ValueError):
                    collect_games(frame, root / "unused", **options)
                self.assertFalse((root / "unused").exists())
            with self.assertRaises(ValueError):
                collect_games(frame, root)

    def test_rate_limit_stops_before_recording_a_fake_zero_game(self):
        FakeClient.blocked = True
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.collect2.SteamClient", FakeClient):
            root = Path(directory)
            self.setup_data(root)
            report = collect_more_data(root, target=2, limit=2)
            self.assertIn("429", report["stop_reason"])
            self.assertEqual(report["retained_before_content_screen"], 0)
            self.assertFalse(report["complete"])

    def test_interrupted_checkpoint_recovers_only_the_last_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.jsonl"
            path.write_bytes(b'{"appid":1}\n{"appid":')
            self.assertEqual(read_progress(path), [{"appid": 1}])
            self.assertEqual(path.read_bytes(), b'{"appid":1}\n')
            path.write_bytes(b'{"appid":1}')
            self.assertEqual(read_progress(path), [{"appid": 1}])
            self.assertTrue(path.read_bytes().endswith(b"\n"))


class ResponseTests(unittest.TestCase):
    def test_rate_limit_is_not_retried(self):
        error = HTTPError("https://example.invalid", 429, "Too many requests", {}, io.BytesIO(b"rate limited"))
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.acquire.urlopen", side_effect=error) as fetch:
            with self.assertRaises(AcquisitionError) as caught:
                SteamClient(directory).get("test", "https://example.invalid")
            self.assertEqual(caught.exception.http_status, 429)
            self.assertEqual(fetch.call_count, 1)

    def test_invalid_counts_are_rejected_and_window_is_explicit(self):
        for payload, method in (({"response": {"result": 1}}, "fetch_current_players"),
                                ({"response": {"query_summary": {"total_reviews": 0}}}, "fetch_reviews")):
            client = SteamClient("unused")
            with patch.object(client, "get", return_value=Snapshot(payload, "", "")):
                with self.assertRaises(AcquisitionError):
                    getattr(client, method)(42)
        client = SteamClient("unused")
        with self.assertRaises(ValueError):
            client.fetch_reviews(42, date_range_start=1)


if __name__ == "__main__":
    unittest.main()
