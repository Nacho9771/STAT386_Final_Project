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

# SteamSpy and the Steam Store spell some tags differently. Store spellings
# are mapped to SteamSpy's so each tag is counted once.
TAG_SPELLINGS = {"Roguelite": "Rogue-lite", "Roguelike": "Rogue-like",
                 "Puzzle Platformer": "Puzzle-Platformer", "Base Building": "Base-Building",
                 "Mouse Only": "Mouse only", "eSports": "e-sports"}

# Yes/no columns. Some can be blank (unknown), so they use pandas'
# nullable "boolean" type, which allows True, False, or <NA>.
BOOLEAN_COLUMNS = ["is_free", "release_date_parse_failed",
                   "self_published_name_match", "frame_store_date_match"]


def _parse_json_list(value) -> list:
    """Return a Python list from a JSON-array string; blank becomes []."""
    if pd.isna(value) or value == "":
        return []
    return json.loads(value)


def load_final_data(data_dir: str | Path = "data", *, version: int = 1) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load the content-screened game and tag tables with proper types.

    Parameters
    ----------
    data_dir : str or Path
        The project's data folder, containing ``final/games.csv`` and
        ``final/game_tags.csv``. Defaults to ``"data"`` (run from the repo root).
    version : int, default 1
        1 loads the preserved original exports; 2 loads games2.csv and
        game_tags2.csv. Check collection2.json before treating version 2 as complete.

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
    if version not in (1, 2):
        raise ValueError("Choose version=1 (original) or version=2 (expanded collection)")
    folder = Path(data_dir) / "final"
    suffix = "2" if version == 2 else ""
    games = pd.read_csv(folder / f"games{suffix}.csv", encoding="utf-8")
    tags = pd.read_csv(folder / f"game_tags{suffix}.csv", encoding="utf-8")

    games["release_date"] = pd.to_datetime(games["release_date"], errors="coerce")
    for column in LIST_COLUMNS:
        games[column] = games[column].apply(_parse_json_list)
    for column in BOOLEAN_COLUMNS:
        games[column] = games[column].astype("boolean")

    # Defensive check: every tag row should belong to a game in the table.
    tags = tags[tags["appid"].isin(games["appid"])].reset_index(drop=True)
    tags["tag"] = tags["tag"].replace(TAG_SPELLINGS)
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
    # Floating-point rounding can leave tiny values like -2e-17 where the true
    # answer is exactly 0 (e.g. 0 positive out of 10), so keep results in [0, 1].
    return ((center - margin) / denominator).clip(lower=0, upper=1)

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
    # reset_index avoids errors if the caller's table has repeated row labels,
    # e.g. after combining two tag tables with pd.concat.
    common = tags[tags["tag"].isin(common_tags)].reset_index(drop=True)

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

def tag_summary(games: pd.DataFrame, tags: pd.DataFrame, min_games: int = 30) -> pd.DataFrame:
    """Compare games with each common tag against games without it.

    Parameters
    ----------
    games : DataFrame
        Game table from ``load_final_data``. Review features are added
        automatically if ``add_review_features`` has not been run.
    tags : DataFrame
        Tag table from ``load_final_data``.
    min_games : int, default 30
        Only tags on at least this many games are summarized.

    Returns
    -------
    DataFrame
        One row per tag, sorted from most to least reviewed relative to
        games without the tag. Columns:
        n_games          games with the tag
        median_reviews   median review count among those games
        p75_reviews      75th percentile of review count (the upper end
                         without depending on one breakout hit)
        pct_10_reviews   share of those games with 10 or more reviews
        median_wilson    median Wilson score (games with reviews only)
        median_price     median undiscounted price, to spot price effects
        log_review_diff  median log reviews with the tag minus without it
        review_ratio     exp(log_review_diff): 2.0 means tagged games
                         typically get about twice the reviews
        pct_store_tags   share of those games whose tags came from the
                         Steam Store fallback rather than SteamSpy
        top_game         the most-reviewed game with the tag

    Notes
    -----
    This is a descriptive, unadjusted comparison. It does not account for
    release age, price, or tag source, all of which are associated with
    review counts. Games with Store-fallback tags have far fewer reviews
    (median 1 vs 11), so a tag with a high pct_store_tags can look less
    popular partly because of where its data came from. Use regression
    models for adjusted comparisons. Associations, not causes.

    A tag carried by every game with tag data has no comparison group, so
    its log_review_diff and review_ratio are NaN; such tags sort last.
    """
    if "log_reviews" not in games.columns:
        games = add_review_features(games)
    matrix = tag_matrix(games, tags, min_games)
    by_game = games.set_index("appid").loc[matrix.index]

    rows = []
    for tag in matrix.columns:
        # Boolean masks: games with the tag, and games known not to have it.
        has = matrix[tag].eq(1).fillna(False).to_numpy(dtype=bool)
        lacks = matrix[tag].eq(0).fillna(False).to_numpy(dtype=bool)
        with_tag, without_tag = by_game[has], by_game[lacks]

        log_diff = with_tag["log_reviews"].median() - without_tag["log_reviews"].median()
        rows.append({
            "tag": tag,
            "n_games": int(has.sum()),
            "median_reviews": with_tag["review_total"].median(),
            "p75_reviews": with_tag["review_total"].quantile(0.75),
            "pct_10_reviews": with_tag["has_10_reviews"].mean(),
            "median_wilson": with_tag["wilson_score"].median(),
            "median_price": with_tag["base_price_usd"].median(),
            "log_review_diff": log_diff,
            "review_ratio": np.exp(log_diff),
            "pct_store_tags": (with_tag["tag_source"] == "steam_store").mean(),
            "top_game": with_tag.loc[with_tag["review_total"].idxmax(), "name"],
        })
    return pd.DataFrame(rows).sort_values("log_review_diff", ascending=False).reset_index(drop=True)

def compare_tag(games: pd.DataFrame, tags: pd.DataFrame, tag: str, by: str | None = None) -> pd.DataFrame:
    """Compare games with one tag against games without it, optionally within groups.

    Parameters
    ----------
    games : DataFrame
        Game table from ``load_final_data``. Review features are added
        automatically if needed.
    tags : DataFrame
        Tag table from ``load_final_data``.
    tag : str
        The tag to compare, e.g. ``"Puzzle"``.
    by : str, optional
        A column of ``games`` to split the comparison by, such as a release
        year or price band. Comparing within groups is a simple way to
        account for that variable: if the tag's pattern holds inside every
        group, the variable does not explain it away.

    Returns
    -------
    DataFrame
        One row per (group, has_tag) combination with ``n_games``,
        ``median_reviews``, ``pct_10_reviews``, and ``median_wilson``.
        Without ``by``, there are just two rows: with and without the tag.

    Notes
    -----
    Games with no tag data at all are left out, since whether they have the
    tag is unknown. Small groups give unstable medians, so check ``n_games``.
    """
    if "log_reviews" not in games.columns:
        games = add_review_features(games)
    tagged_ids = set(tags.loc[tags["tag"] == tag, "appid"])
    known = games[games["appid"].isin(tags["appid"])].copy()
    known["has_tag"] = known["appid"].isin(tagged_ids)

    keys = ["has_tag"] if by is None else [by, "has_tag"]
    result = known.groupby(keys, observed=True).agg(
        n_games=("appid", "size"),
        median_reviews=("review_total", "median"),
        pct_10_reviews=("has_10_reviews", "mean"),
        median_wilson=("wilson_score", "median"),
    )
    return result.reset_index()


def drop_price_outliers(games: pd.DataFrame, tags: pd.DataFrame,
                        max_price: float = 100.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Remove games priced above ``max_price`` from both tables.

    Parameters
    ----------
    games, tags : DataFrame
        Tables from ``load_final_data``.
    max_price : float, default 100.0
        Games with a ``base_price_usd`` above this are removed.

    Returns
    -------
    games, tags : DataFrame
        Copies without the excluded games. A game with a missing price is kept.

    Notes
    -----
    Nearly every indie game in our data costs under $30, and the most
    expensive ordinary listings cost about $55. A cluster of listings sits at
    exactly $199.99, often near-identical titles from the same developer,
    with reviews describing them as scams. They are not comparable to the
    rest of the sample, so analyses exclude them with this explicit rule
    rather than by hand.
    """
    keep = ~(games["base_price_usd"] > max_price)
    kept_games = games[keep].reset_index(drop=True)
    kept_tags = tags[tags["appid"].isin(kept_games["appid"])].reset_index(drop=True)
    return kept_games, kept_tags
