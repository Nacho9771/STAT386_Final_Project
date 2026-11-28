"""Content-screening rules use synthetic test fixtures only."""
import unittest
import csv
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from stat386_final_project.acquire import AcquisitionError, Snapshot, save_json
from stat386_final_project.clean import screen_content, prepare_safe_tables

class ContentTests(unittest.TestCase):
    def test_mature_descriptors_override_benign_tags(self):
        for descriptor in (1, 2, 3, 4, 5):
            store = {"name": "Test game", "content_descriptors": {"ids": [descriptor]}}
            self.assertEqual(screen_content(store, ["Indie"])[0], "exclude")

    def test_missing_evidence_is_held_for_review(self):
        for store, tags in ((None, ["Indie"]), ({"name": "Test"}, ["Indie"]),
                            ({"content_descriptors": {"ids": []}}, []),
                            ({"content_descriptors": {"ids": [9]}}, ["Indie"])):
            self.assertEqual(screen_content(store, tags)[0], "review")

    def test_tags_title_and_known_empty_descriptors(self):
        store = {"name": "Test game", "content_descriptors": {"ids": []}}
        self.assertEqual(screen_content(store, ["Indie", "Puzzle"]), ("include", []))
        self.assertEqual(screen_content(store, ["Indie", "Mature"])[0], "exclude")
        self.assertEqual(screen_content({**store, "name": "NSFW test"}, ["Indie"])[0], "exclude")

    def test_export_keeps_descriptive_fields_without_reintroducing_excluded_games(self):
        title = "A Tiny Adventure: Volume II"
        developers = json.dumps(["Studio, Ltd.", "Second Studio"])
        publishers = json.dumps(["Publisher A", "Publisher B"])
        game = {"appid": "1", "name": title, "developers": developers,
                "publishers": publishers, "release_date_raw": "Jan 2, 2023",
                "release_date": "2023-01-02", "genres": '["Indie", "Adventure"]',
                "review_total": "0", "base_price_usd": "9.99",
                "current_price_usd": "4.99", "currency": "USD"}
        games = [game, {**game, "appid": "2", "name": "Excluded game"},
                 {**game, "appid": "3", "name": "Unavailable metadata"}]
        tags = [{"appid": g["appid"], "tag": "Indie", "votes": "5"} for g in games]

        class SavedClient:
            requests = 0
            def __init__(self, *args, **kwargs):
                pass
            def fetch_store_details(self, appid):
                if appid == 3:
                    raise AcquisitionError("Synthetic unavailable metadata")
                store = {"name": games[appid - 1]["name"],
                         "content_descriptors": {"ids": [] if appid == 1 else [5]}}
                return Snapshot({str(appid): {"data": store}}, "2026-11-21T12:00:00+00:00", "fixture")
            def close(self):
                pass

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            self.assertTrue(root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            supporting = root / "supporting"
            supporting.mkdir()
            for filename, rows in (("study_games.csv", games), ("study_game_tags.csv", tags)):
                with (supporting / filename).open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)
            save_json(supporting / "data_dictionary.json", {
                "encoding": "UTF-8; missing values are blank; list columns contain JSON arrays",
                "fields": {k: "Synthetic field definition" for k in set(game) | set(tags[0])}})
            with patch("stat386_final_project.acquire.SteamClient", SavedClient):
                summary = prepare_safe_tables(root)
            with (root / "final/games.csv").open(encoding="utf-8", newline="") as stream:
                exported = list(csv.DictReader(stream))
            with (root / "final/game_tags.csv").open(encoding="utf-8", newline="") as stream:
                exported_tags = list(csv.DictReader(stream))
            self.assertEqual(summary["decision_counts"], {"include": 1, "exclude": 1, "review": 1})
            self.assertFalse(summary["names_anonymized"])
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["name"], title)
            self.assertEqual(exported[0]["developers"], developers)
            self.assertEqual(exported[0]["publishers"], publishers)
            self.assertEqual(exported[0]["release_date_raw"], "Jan 2, 2023")
            self.assertEqual(exported[0]["review_total"], "0")
            self.assertEqual(exported[0]["steam_store_url"], "https://store.steampowered.com/app/1/")
            self.assertEqual([t["appid"] for t in exported_tags], ["1"])
            dictionary = json.loads((root / "final/data_dictionary.json").read_text(encoding="utf-8"))
            self.assertEqual(set(exported[0]), set(dictionary["columns_by_file"]["games.csv"]))
            self.assertIn("Steam Store", dictionary["fields"]["name"])

