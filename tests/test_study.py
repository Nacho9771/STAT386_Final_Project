"""Sampling-frame and study tests use small synthetic catalogs only."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import csv
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stat386_final_project.acquire import AcquisitionError, Snapshot, SteamClient, SPY_URL, load_json, save_json
from stat386_final_project.study import build_frame, build_search_frame, bundle_snapshots, catalog_header, collect_study, parse_catalog_page
from test_acquisition import fixture


def html_row(appid, date="Jan 2, 2023"):
    return (f'<a data-ds-appid="{appid}" class="search_result_row">'
            f'<span class="title">Test &amp; Game {appid}</span>'
            f'<div class="search_released responsive_secondrow">{date}</div></a>')


class FrameTests(unittest.TestCase):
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
            with patch("stat386_final_project.study.CATALOG_SHA256", checksum):
                frame = build_frame(directory, offline=True)
            self.assertTrue(frame["complete"])
            self.assertEqual(frame["sampling_pool_size"], 8)
            self.assertEqual(frame["duplicate_ids"], 1)
            self.assertNotIn(7, [r["appid"] for r in frame["candidates"]])
            self.assertNotIn(8, [r["appid"] for r in frame["candidates"]])
            self.assertNotIn("999999", str(frame["candidates"]))
            self.assertEqual(frame["indie_evidence_counts"]["catalog_snapshot_genre_fallback"], 1)

    def test_dates_unknowns_and_exact_tag_evidence(self):
        rows = parse_catalog_page(html_row(1) + html_row(2, "Coming soon"))
        self.assertEqual(rows[0]["search_release_date"], "2023-01-02")
        self.assertIsNone(rows[1]["search_release_date"])
        self.assertEqual(rows[0]["indie_evidence"], "steam_search_Indie_tag_492")
        self.assertIn("Test & Game", rows[0]["name"])

    def test_all_pages_are_enumerated_and_old_dates_are_auditable(self):
        class FakeClient:
            requests = 0
            cache_hits = 0

            def __init__(self, *args, **kwargs):
                pass

            def get(self, source, url, params):
                self.requests += 1
                start = params["start"]
                html = "".join(html_row(i) for i in range(1, 101)) if start == 0 else (
                    html_row(101, "Jan 1, 2019") + html_row(102, "Coming soon") if start == 100 else "")
                return Snapshot({"success": 1, "start": start, "total_count": 102,
                                 "results_html": html}, "2026-11-21T00:00:00+00:00", "synthetic")
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.study.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            frame = build_search_frame(directory)
            self.assertTrue(frame["complete"])
            self.assertEqual([p["offset"] for p in frame["pages"]], [0, 100, 200])
            self.assertEqual(frame["catalog_unique_ids"], 102)
            self.assertEqual(frame["sampling_pool_size"], 101)
            self.assertIn(102, [c["appid"] for c in frame["candidates"]])
            observed = load_json(Path(directory) / "study/catalog_observed.json.gz")
            self.assertEqual(len(observed["candidates"]), 102)

    def test_rounded_offset_stops_frame_before_sampling(self):
        class FakeClient:
            requests = 0
            cache_hits = 0

            def __init__(self, *args, **kwargs):
                pass

            def get(self, source, url, params):
                return Snapshot({"success": 1, "start": 0, "total_count": 200,
                                 "results_html": "".join(html_row(i) for i in range(1, 101))}, "", "synthetic")
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.study.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            with self.assertRaises(AcquisitionError):
                build_search_frame(directory)
            self.assertFalse(load_json(Path(directory) / "study/sampling_frame.json")["complete"])


class StudyTests(unittest.TestCase):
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
            with ZipFile(root / "snapshots.zip") as z:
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
        with tempfile.TemporaryDirectory() as directory, patch("stat386_final_project.study.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            frame = {"complete": True, "finished_at": "synthetic", "coverage": "synthetic",
                     "pool_release_year_counts": {"2023": 21}, "candidates": [
                         {"appid": i, "name": f"Test {i}", "search_release_date": "2023-01-02",
                          "indie_evidence": "steam_search_Indie_tag_492"} for i in [*range(20), 4142910]]}
            save_json(Path(directory) / "study/sampling_frame.json", frame)
            first = collect_study(directory, target=20, prepare=False)
            csv_path = Path(directory) / "study/study_games.csv"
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
            save_json(Path(directory) / "study/sampling_frame.json", {"complete": False})
            with self.assertRaises(AcquisitionError):
                collect_study(directory, target=1)

    def test_partial_collection_cannot_overwrite_data_in_offline_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "study"
            save_json(root / "sampling_frame.json", {"complete": True, "candidates": []})
            save_json(root / "study_validation.json", {"collection_complete": False, "target": 1000})
            data = root / "study_games.csv"
            data.write_text("existing live data\n")
            with self.assertRaises(AcquisitionError):
                collect_study(directory, target=1000, offline=True)
            self.assertEqual(data.read_text(), "existing live data\n")


if __name__ == "__main__":
    unittest.main()
