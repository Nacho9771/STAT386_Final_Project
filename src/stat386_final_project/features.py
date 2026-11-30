"""Turn the final project CSVs into analysis-ready pandas tables.

The acquisition and cleaning steps write every column as text in
``data/final/``. The functions here load those files with the right types
and add the derived variables the analysis uses.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import numpy as np

# Columns stored as JSON arrays, e.g. '["Indie", "RPG"]'.
LIST_COLUMNS = ["developers", "publishers", "genres", "quality_flags"]

# Yes/no columns. Some can be blank (unknown), so they use pandas'
# nullable "boolean" type, which allows True, False, or <NA>.
BOOLEAN_COLUMNS = ["is_free", "release_date_parse_failed",
                   "self_published_name_match", "frame_store_date_match"]


def _parse_json_list(value) -> list:
    """Return a Python list from a JSON-array string; blank becomes []."""
    if pd.isna(value) or value == "":
        return []
    return json.loads(value)


def load_final_data(data_dir: str | Path = "data") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load the content-screened game and tag tables with proper types.

    Parameters
    ----------
    data_dir : str or Path
        The project's data folder, containing ``final/games.csv`` and
        ``final/game_tags.csv``. Defaults to ``"data"`` (run from the repo root).

    Returns
    -------
    games : DataFrame
        One row per game, indexed by nothing special; ``appid`` is the key.
        Numeric columns are numbers, blanks are missing values (not zero),
        ``release_date`` is a datetime, and the JSON array columns
        (developers, publishers, genres, quality_flags) are Python lists.
    tags : DataFrame
        One row per (game, tag) pair. Only games present in ``games`` are kept.

    Notes
    -----
    Missing values stay missing. A blank ``review_positive_fraction`` means
    the game has no reviews, not that its score is zero.
    """
    folder = Path(data_dir) / "final"
    games = pd.read_csv(folder / "games.csv", encoding="utf-8")
    tags = pd.read_csv(folder / "game_tags.csv", encoding="utf-8")

    games["release_date"] = pd.to_datetime(games["release_date"], errors="coerce")
    for column in LIST_COLUMNS:
        games[column] = games[column].apply(_parse_json_list)
    for column in BOOLEAN_COLUMNS:
        games[column] = games[column].astype("boolean")

    # Defensive check: every tag row should belong to a game in the table.
    tags = tags[tags["appid"].isin(games["appid"])].reset_index(drop=True)
    return games, tags

def wilson_lower_bound(positive, total, z: float = 1.96) -> pd.Series:
    """Score each game's reviews conservatively, accounting for sample size.

    The raw positive fraction (positive / total) overrates games with few
    reviews: a game with 1 positive review out of 1 scores 100%, higher than
    a game with 900 out of 1,000. The Wilson lower bound fixes this by
    reporting the low end of a confidence interval for the true positive
    fraction. With many reviews the interval is narrow and the bound stays
    close to the raw fraction; with few reviews it is wide and the bound is
    pulled down. Games are only credited with the quality their sample size
    can support.

    Parameters
    ----------
    positive : number, list, or Series
        Count of positive reviews for each game.
    total : number, list, or Series
        Count of all reviews for each game (positive + negative).
    z : float, default 1.96
        Standard normal critical value; 1.96 gives a 95% confidence interval.

    Returns
    -------
    Series
        The lower bound for each game, between 0 and 1.

    Notes
    -----
    Games with zero reviews return NaN, not 0: their quality is unknown,
    not bad. Zeros are replaced with NaN before any arithmetic, so the
    missing value carries through the formula instead of causing a
    divide-by-zero error.

    Examples
    --------
    >>> wilson_lower_bound([3, 900, 0], [3, 1000, 0]).round(3).tolist()
    [0.438, 0.88, nan]
    """
    # Treat 0 reviews as missing so the formula returns NaN instead of dividing by zero.
    n = pd.Series(total, dtype="float64").replace(0, np.nan)
    p_hat = positive / n
    center = p_hat + z**2 / (2*n)
    margin = z * np.sqrt(p_hat*(1 - p_hat) / n + z**2 / (4*n**2))
    denominator = 1 + z**2 / n
    return (center - margin) / denominator

def add_review_features(games: pd.DataFrame) -> pd.DataFrame:
    """Add the review-based variables used in the analysis.

    Parameters
    ----------
    games : DataFrame
        Game table from ``load_final_data``; needs ``review_total`` and
        ``review_positive``.

    Returns
    -------
    DataFrame
        A copy of ``games`` with three new columns:
        ``log_reviews`` (log(1 + review_total), our main popularity measure),
        ``wilson_score`` (sample-size-adjusted review quality), and
        ``has_10_reviews`` (True when a game has at least 10 reviews).

    Notes
    -----
    log(1 + x) is used instead of log(x) because 0 reviews would make
    log(x) undefined. The input table is not modified.
    """
    games = games.copy()
    games["log_reviews"] = np.log1p(games["review_total"])
    games["wilson_score"] = wilson_lower_bound(games["review_positive"], games["review_total"])
    games["has_10_reviews"] = games["review_total"] >= 10
    return games

def tag_matrix(games: pd.DataFrame, tags: pd.DataFrame, min_games: int = 30) -> pd.DataFrame:
    """Reshape the tag table into one row per game and one 0/1 column per tag.

    Parameters
    ----------
    games : DataFrame
        Game table from ``load_final_data``; sets which games appear and in
        what order.
    tags : DataFrame
        Tag table from ``load_final_data`` (one row per game-tag pair).
    min_games : int, default 30
        Keep only tags that appear on at least this many games. Rare tags
        are dropped because a comparison based on a handful of games is
        mostly noise.

    Returns
    -------
    DataFrame
        Indexed by ``appid``, one column per common tag (most common first).
        1 means the game has the tag, 0 means it does not. A game with no
        tag data at all gets <NA> in every column rather than 0s.

    Notes
    -----
    Only tag presence is used. Tag vote counts are ignored because
    SteamSpy votes and Store tag counts are not on the same scale.
    """
    # 1. Count how many distinct games carry each tag; keep the common ones.
    counts = tags.groupby("tag")["appid"].nunique()
    common_tags = counts[counts >= min_games].sort_values(ascending=False).index
    common = tags[tags["tag"].isin(common_tags)]

    # 2. Cross-tabulate: rows = games, columns = tags, cells = count of pairs.
    #    clip(upper=1) turns any accidental duplicate into a plain 1.
    matrix = pd.crosstab(common["appid"], common["tag"]).clip(upper=1)

    # 3. Line rows up with the games table. Games with only rare tags would
    #    be missing from the crosstab, so they are added back as all 0s.
    matrix = matrix.reindex(index=games["appid"], columns=common_tags, fill_value=0)

    # 4. A game with no tag rows at all is unknown, not "has none of these tags".
    #    "Int8" is pandas' nullable integer type, so it can hold <NA>.
    matrix = matrix.astype("Int8")
    has_tags = matrix.index.isin(tags["appid"])
    matrix.loc[~has_tags] = pd.NA

    matrix.columns.name = None
    return matrix