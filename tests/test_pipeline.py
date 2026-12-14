"""Sampling-frame and study tests use small synthetic catalogs only."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stat386_final_project.acquire import AcquisitionError, Snapshot, SteamClient, SPY_URL, load_json, save_json
from stat386_final_project.pipeline import build_frame, bundle_snapshots, catalog_header, collect_study
from test_acquisition import fixture



class FrameTests(unittest.TestCase):
    def test_custom_frame_bounds_and_existing_frame_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "external/steam_catalog.csv"
            source.parent.mkdir()
            with source.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["AppID", "Name", "Release date", "Genres", "Tags"])
                writer.writerows([[1, "Older", "Jan 1, 2018", "Indie", "Indie"],
                                  [2, "Newer", "Jan 1, 2023", "Indie", "Indie"]])
            checksum = hashlib.sha256(source.read_bytes()).hexdigest()
            with patch("stat386_final_project.pipeline.CATALOG_SHA256", checksum):
                frame = build_frame(directory, offline=True, release_start="2018-01-01", release_end="2018-12-31")
                self.assertTrue(frame["complete"])
                self.assertEqual([c["appid"] for c in frame["candidates"]], [1])
                before = (Path(directory) / "supporting/sampling_frame.json").read_bytes()
                with self.assertRaises(AcquisitionError):
                    build_frame(directory, offline=True)
                self.assertEqual((Path(directory) / "supporting/sampling_frame.json").read_bytes(), before)

    def test_pinned_frame_uses_identifiers_not_reference_outcomes(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            source = Path(directory) / "external/steam_catalog.csv"
            source.parent.mkdir()
            with source.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["AppID", "Name", "Release date", "DiscountDLC count", "Genres", "Tags", "Positive"])
                rows = [[year, f"Game {year}", f"Jan 1, {year}", "0", "0", "Indie", "Indie,Action", "999999"] for year in range(2020, 2026)]
                rows += [rows[0], [7, "Old", "Jan 1, 2019", "0", "0", "Indie", "Indie", "999999"],
                         [8, "No Indie tag", "Jan 1, 2024", "0", "0", "Indie", "Action", "999999"],
                         [9, "Genre fallback", "Jan 1, 2024", "0", "0", "Indie", "", "999999"],
                         [10, "Unknown date", "Coming soon", "0", "0", "Indie", "Indie", "999999"]]
                writer.writerows(rows)
            checksum = hashlib.sha256(source.read_bytes()).hexdigest()
            with patch("stat386_final_project.pipeline.CATALOG_SHA256", checksum):
                frame = build_frame(directory, offline=True)
            self.assertTrue(frame["complete"])
            self.assertEqual(frame["sampling_pool_size"], 8)
            self.assertEqual(frame["duplicate_ids"], 1)
            self.assertNotIn(7, [r["appid"] for r in frame["candidates"]])
            self.assertNotIn(8, [r["appid"] for r in frame["candidates"]])
            self.assertNotIn("999999", str(frame["candidates"]))
            self.assertEqual(frame["indie_evidence_counts"]["catalog_snapshot_genre_fallback"], 1)





class PipelineTests(unittest.TestCase):
    def test_reused_archive_members_survive_rebundling(self):
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "raw/steamspy/first.json"
            saved = {"source": "steamspy", "url": "https://example.invalid", "params": {},
                     "collected_at": "2026-01-01T00:00:00+00:00", "payload": {"appid": 1}}
            save_json(path, saved)
            bundle_snapshots(root)
            path.unlink()
            save_json(root / "raw/steamspy/second.json", {**saved, "payload": {"appid": 2}})
            result = bundle_snapshots(root, existing_archive=root / "source/snapshots.zip")
            self.assertEqual(result["snapshots"], 2)
            with ZipFile(root / "source/snapshots.zip") as archive:
                self.assertEqual(json.loads(archive.read("raw/steamspy/first.json")), saved)

    def test_archive_only_cache_preserves_provenance_and_excludes_private_records(self):
        from hashlib import sha256
        from urllib.parse import urlencode
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            url = SPY_URL + "?" + urlencode(sorted({"request": "appdetails", "appid": 42}.items()))
            digest = sha256(url.encode()).hexdigest()[:20]
            saved = {"source": "steamspy", "url": SPY_URL, "params": {"request": "appdetails", "appid": 42},
                     "collected_at": "2026-11-21T00:00:00+00:00", "payload": {"appid": 42, "tags": {"Rare tag": 1}}}
            snapshot_path = root / "raw/steamspy" / f"{digest}-test.json"
            save_json(snapshot_path, saved)
            save_json(root / "raw/reviews/private.json", {"author": "private test reviewer"})
            result = bundle_snapshots(root)
            self.assertEqual(result["snapshots"], 1)
            self.assertTrue(snapshot_path.exists())
            with ZipFile(root / "source/snapshots.zip") as z:
                self.assertFalse(any(n.startswith("raw/reviews/") for n in z.namelist()))
            # Hide the loose fixture to demonstrate ZIP-only access.
            snapshot_path.unlink()
            with patch("stat386_final_project.acquire.urlopen") as fetch:
                client = SteamClient(root / "raw", offline=True)
                replay = client.fetch_steamspy(42)
                client.close()
                self.assertEqual(replay.payload, saved["payload"])
                self.assertEqual(replay.collected_at, saved["collected_at"])
                self.assertIn("snapshots.zip!/", replay.path)
                self.assertFalse(snapshot_path.exists())
                fetch.assert_not_called()

    def test_reference_header_repair_is_explicit(self):
        self.assertEqual(catalog_header(["AppID", "Name", "Release date", "DiscountDLC count", "Genres", "Tags"]),
                         ["AppID", "Name", "Release date", "Discount", "DLC count", "Genres", "Tags"])

    def test_random_order_is_frozen_and_reproducible(self):
        class FakeClient:
            requests = 0
            cache_hits = 0

            def __init__(self, *args, **kwargs):
                pass

            def get_source(self, appid, source):
                snapshots = fixture()
                store = snapshots["store"].payload.pop("42")
                store["data"]["steam_appid"] = appid
                snapshots["store"].payload[str(appid)] = store
                snapshots["steamspy"].payload["appid"] = appid
                return snapshots[source]

            def fetch_store_details(self, appid):
                if appid == 4142910:
                    raise AcquisitionError("Store metadata unavailable for appid 4142910")
                return self.get_source(appid, "store")
            def fetch_steamspy(self, appid): return self.get_source(appid, "steamspy")
            def fetch_reviews(self, appid): return self.get_source(appid, "reviews")
            def fetch_current_players(self, appid): return self.get_source(appid, "players")
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.pipeline.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            frame = {"complete": True, "finished_at": "synthetic", "coverage": "synthetic",
                     "pool_release_year_counts": {"2023": 21}, "candidates": [
                         {"appid": i, "name": f"Test {i}", "search_release_date": "2023-01-02",
                          "indie_evidence": "steam_search_Indie_tag_492"} for i in [*range(20), 4142910]]}
            save_json(Path(directory) / "supporting/sampling_frame.json", frame)
            first = collect_study(directory, target=20, prepare=False)
            csv_path = Path(directory) / "supporting/study_games.csv"
            self.assertFalse(csv_path.exists())
            self.assertFalse(first["prepared_tables"])
            second = collect_study(directory, target=20, offline=True)
            original = csv_path.read_bytes()
            collect_study(directory, target=20, offline=True)
            self.assertEqual(original, csv_path.read_bytes())
            self.assertEqual(first["retained"], 20)
            self.assertEqual(first["source_failure_counts"], {"store": 1})
            self.assertEqual(second["validation"]["errors"], [])
            self.assertEqual(first["validation"]["tag_rows"], 620)
            self.assertIsNone(first["tag_frequency_filter"])
            with self.assertRaises(AcquisitionError):
                collect_study(directory, target=5, seed=99)

    def test_incomplete_frame_cannot_be_used(self):
        with tempfile.TemporaryDirectory() as directory:
            save_json(Path(directory) / "supporting/sampling_frame.json", {"complete": False})
            with self.assertRaises(AcquisitionError):
                collect_study(directory, target=1)

    def test_partial_collection_cannot_overwrite_data_in_offline_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "supporting"
            save_json(root / "sampling_frame.json", {"complete": True, "candidates": []})
            save_json(root / "study_validation.json", {"collection_complete": False, "target": 1000})
            data = root / "study_games.csv"
            data.write_text("existing live data\n")
            with self.assertRaises(AcquisitionError):
                collect_study(directory, target=1000, offline=True)
            self.assertEqual(data.read_text(), "existing live data\n")


if __name__ == "__main__":
    unittest.main()
