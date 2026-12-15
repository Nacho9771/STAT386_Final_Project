"""Tests for the analysis and plotting functions.

These use small synthetic tables, so the expected answers can be worked out
by hand and the tests do not depend on the collected data.
"""
import math
import tempfile
import unittest
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # draw figures without opening windows
import numpy as np
import pandas as pd

from stat386_final_project import (add_review_features, compare_tag, drop_price_outliers, load_final_data, plot_review_distribution,
                                   plot_reviews_vs, plot_tag_comparison, tag_matrix, tag_summary,
                                   wilson_lower_bound)


def make_games():
    """Four games with hand-picked review counts and prices."""
    return pd.DataFrame({
        "appid": [1, 2, 3, 4],
        "name": ["Alpha", "Beta", "Gamma", "Delta"],
        "review_positive": [9, 90, 0, 3],
        "review_total": [10, 100, 0, 3],
        "base_price_usd": [5.0, 10.0, 2.0, 1.0],
        "days_since_release": [100, 200, 300, 400],
        "tag_source": ["steamspy", "steamspy", "steam_store", "steamspy"],
    })


def make_tags():
    """Puzzle is on 3 games, Action on 2, Rare on 1. Game 3 has no tags."""
    return pd.DataFrame({
        "appid": [1, 2, 4, 1, 2, 4],
        "tag": ["Puzzle", "Puzzle", "Puzzle", "Action", "Action", "Rare"],
    })


class WilsonTests(unittest.TestCase):
    def test_known_values(self):
        result = wilson_lower_bound([3, 900], [3, 1000])
        self.assertAlmostEqual(result[0], 0.4385, places=3)
        self.assertAlmostEqual(result[1], 0.8798, places=3)

    def test_zero_reviews_is_missing_not_zero(self):
        result = wilson_lower_bound([0], [0])
        self.assertTrue(math.isnan(result[0]))

    def test_few_reviews_score_below_raw_fraction(self):
        # 1 out of 1 is 100% raw, but the bound should be far lower.
        self.assertLess(wilson_lower_bound([1], [1])[0], 0.5)

    def test_stays_between_zero_and_one(self):
        result = wilson_lower_bound([0, 5, 50], [10, 5, 50])
        self.assertTrue(((result >= 0) & (result <= 1)).all())


class ReviewFeatureTests(unittest.TestCase):
    def test_adds_columns_without_changing_input(self):
        games = make_games()
        result = add_review_features(games)
        self.assertNotIn("log_reviews", games.columns)  # original untouched
        for column in ("log_reviews", "wilson_score", "has_10_reviews"):
            self.assertIn(column, result.columns)

    def test_values(self):
        result = add_review_features(make_games())
        self.assertEqual(result["log_reviews"][2], 0.0)  # log(1 + 0)
        self.assertAlmostEqual(result["log_reviews"][0], math.log(11))
        self.assertEqual(result["has_10_reviews"].tolist(), [True, True, False, False])
        self.assertTrue(math.isnan(result["wilson_score"][2]))


class TagMatrixTests(unittest.TestCase):
    def test_min_games_drops_rare_tags(self):
        matrix = tag_matrix(make_games(), make_tags(), min_games=2)
        self.assertEqual(list(matrix.columns), ["Puzzle", "Action"])  # most common first

    def test_rows_follow_games_and_mark_presence(self):
        matrix = tag_matrix(make_games(), make_tags(), min_games=2)
        self.assertEqual(list(matrix.index), [1, 2, 3, 4])
        self.assertEqual(matrix.loc[1].tolist(), [1, 1])
        self.assertEqual(matrix.loc[4].tolist(), [1, 0])  # Rare was dropped; Action absent

    def test_game_without_tag_data_is_unknown(self):
        matrix = tag_matrix(make_games(), make_tags(), min_games=2)
        self.assertTrue(matrix.loc[3].isna().all())

    def test_duplicate_pairs_count_once(self):
        tags = pd.concat([make_tags(), make_tags().head(1)])
        matrix = tag_matrix(make_games(), tags, min_games=2)
        self.assertEqual(matrix.loc[1, "Puzzle"], 1)


class TagSummaryTests(unittest.TestCase):
    def test_counts_and_ratio(self):
        summary = tag_summary(make_games(), make_tags(), min_games=2).set_index("tag")
        self.assertEqual(summary.loc["Puzzle", "n_games"], 3)
        self.assertEqual(summary.loc["Action", "n_games"], 2)
        self.assertAlmostEqual(summary.loc["Action", "review_ratio"],
                               np.exp(summary.loc["Action", "log_review_diff"]))

    def test_tag_on_every_game_has_no_comparison(self):
        # Puzzle is on every game that has tag data, so there is nothing to compare against.
        summary = tag_summary(make_games(), make_tags(), min_games=2).set_index("tag")
        self.assertTrue(math.isnan(summary.loc["Puzzle", "review_ratio"]))

    def test_comparison_excludes_untagged_games(self):
        # Action: games 1, 2 have it; only game 4 lacks it (game 3 is unknown).
        summary = tag_summary(make_games(), make_tags(), min_games=2).set_index("tag")
        expected = np.median(np.log1p([10, 100])) - np.log1p(3)
        self.assertAlmostEqual(summary.loc["Action", "log_review_diff"], expected)

    def test_sorted_from_most_to_least_reviewed(self):
        summary = tag_summary(make_games(), make_tags(), min_games=2)
        self.assertTrue(summary["log_review_diff"].dropna().is_monotonic_decreasing)
        self.assertTrue(math.isnan(summary["log_review_diff"].iloc[-1]))  # NaN sorts last
        self.assertEqual(summary.loc[0, "top_game"], "Beta")


class CompareTagTests(unittest.TestCase):
    def test_overall_split_leaves_out_untagged_games(self):
        result = compare_tag(make_games(), make_tags(), "Action").set_index("has_tag")
        self.assertEqual(result.loc[True, "n_games"], 2)   # games 1 and 2
        self.assertEqual(result.loc[False, "n_games"], 1)  # game 4; game 3 has no tag data
        self.assertEqual(result.loc[True, "median_reviews"], 55.0)

    def test_split_within_groups(self):
        games = make_games().assign(price_band=["low", "high", "low", "low"])
        result = compare_tag(games, make_tags(), "Action", by="price_band")
        self.assertEqual(set(result["price_band"]), {"low", "high"})
        self.assertEqual(result["n_games"].sum(), 3)


class PriceOutlierTests(unittest.TestCase):
    def test_drops_expensive_games_from_both_tables(self):
        games = make_games().assign(base_price_usd=[5.0, 199.99, 2.0, None])
        kept_games, kept_tags = drop_price_outliers(games, make_tags())
        self.assertEqual(sorted(kept_games["appid"]), [1, 3, 4])  # missing price is kept
        self.assertNotIn(2, set(kept_tags["appid"]))


class LoadTests(unittest.TestCase):
    def test_types_lists_and_spellings(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "final"
            folder.mkdir()
            pd.DataFrame({
                "appid": [1, 2], "release_date": ["2024-03-09", ""],
                "developers": ['["Dev"]', ""], "publishers": ['["Pub"]', '["Pub"]'],
                "genres": ['["Indie", "RPG"]', '["Indie"]'], "quality_flags": ["[]", "[]"],
                "is_free": ["False", "False"], "release_date_parse_failed": ["False", "True"],
                "self_published_name_match": ["True", ""], "frame_store_date_match": ["True", "True"],
                "review_total": [5, ""],
            }).to_csv(folder / "games.csv", index=False)
            pd.DataFrame({"appid": [1, 1, 99], "tag": ["Roguelite", "Puzzle", "Orphan"]}).to_csv(
                folder / "game_tags.csv", index=False)

            games, tags = load_final_data(tmp)

        self.assertEqual(games["genres"][0], ["Indie", "RPG"])
        self.assertEqual(games["developers"][1], [])
        self.assertTrue(pd.isna(games["release_date"][1]))
        self.assertTrue(pd.isna(games["self_published_name_match"][1]))  # unknown stays unknown
        self.assertTrue(pd.isna(games["review_total"][1]))  # blank is missing, not zero
        self.assertEqual(sorted(tags["tag"]), ["Puzzle", "Rogue-lite"])  # spelling unified, orphan dropped


class PlotTests(unittest.TestCase):
    def setUp(self):
        self.games = add_review_features(make_games())

    def test_functions_return_figures(self):
        summary = tag_summary(self.games, make_tags(), min_games=2)
        for fig in (plot_review_distribution(self.games), plot_tag_comparison(summary),
                    plot_reviews_vs(self.games, "base_price_usd")):
            self.assertIsInstance(fig, matplotlib.figure.Figure)
            matplotlib.pyplot.close(fig)

    def test_reviews_vs_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            plot_reviews_vs(self.games, "not_a_column")
        with self.assertRaises(ValueError):
            plot_reviews_vs(make_games(), "base_price_usd")  # review features not added


if __name__ == "__main__":
    unittest.main()
