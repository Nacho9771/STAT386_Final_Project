"""Tests for the retired search enumeration attempt."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from stat386_final_project.acquire import AcquisitionError, Snapshot, load_json
from archive.search_frame import build_search_frame, parse_catalog_page

def html_row(appid, date="Jan 2, 2023"):
    return (f'<a data-ds-appid="{appid}" class="search_result_row">'
            f'<span class="title">Test &amp; Game {appid}</span>'
            f'<div class="search_released responsive_secondrow">{date}</div></a>')


class SearchFrameTests(unittest.TestCase):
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
        with tempfile.TemporaryDirectory() as directory, patch("archive.search_frame.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            frame = build_search_frame(directory)
            self.assertTrue(frame["complete"])
            self.assertEqual([p["offset"] for p in frame["pages"]], [0, 100, 200])
            self.assertEqual(frame["catalog_unique_ids"], 102)
            self.assertEqual(frame["sampling_pool_size"], 101)
            self.assertIn(102, [c["appid"] for c in frame["candidates"]])
            observed = load_json(Path(directory) / "supporting/catalog_observed.json.gz")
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
        with tempfile.TemporaryDirectory() as directory, patch("archive.search_frame.SteamClient", FakeClient), redirect_stdout(io.StringIO()):
            with self.assertRaises(AcquisitionError):
                build_search_frame(directory)
            self.assertFalse(load_json(Path(directory) / "supporting/sampling_frame.json")["complete"])

