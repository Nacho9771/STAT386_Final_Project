"""Turn the final project CSVs into analysis-ready pandas tables.

The acquisition and cleaning steps write every column as text in
``data/final/``. The functions here load those files with the right types
and add the derived variables the analysis uses.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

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
