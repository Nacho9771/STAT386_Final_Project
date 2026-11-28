# Project cheatsheet

**Start here:** use `data/final/` for analysis. The other data folders explain how we got there.

## Final Data Files

| File | What one row means | Size |
|----------------------|----------------------|---------------------------:|
| [games.csv](data/final/games.csv) | One included game | 741 games |
| [game_tags.csv](data/final/game_tags.csv) | One tag attached to one included game | 11,688 rows; 393 distinct tags |
| [data_dictionary.json](data/final/data_dictionary.json) | Definitions and column lists for both CSVs | Reference |

These are the final acquisition/cleaning outputs. Exploratory data analysis (EDA), figures, models, the app, and the report still need to be developed, but please also feel free to improve the CSV files or add anything!

Note: I fixed the explicit content in the data, but could not at all find a way to get historical data. If you guys can find a way, that would be both awesome and magical but I couldn't do it myself and I looked and tested for a while.

## Run the project in Positron

Start with this:

``` powershell
uv sync
uv run python -m stat386_final_project acquire
uv run python -m stat386_final_project clean
uv run python -m unittest discover -s tests -q
```

The main test command runs 24 active checks. Another 12 checks for retired experiments are kept under `archive/tests/`.

Both steps use saved data by default. They work without live API access. For notebooks, select a Python kernel with the project installed.

1.  [acquire.ipynb](acquire.ipynb) checks the sources, frozen sample, and collection audit. It leaves the final CSVs unchanged.
2.  [clean.ipynb](clean.ipynb) reproduces the original tables, screens content, writes the final files, and checks the joins.

Live acquisition requires the explicit `--online` flag. We do not need another collection run to start EDA.

## Basic Data History

``` text
Initial candidate catalog + saved random order
    -> Steam store checks + source responses
    -> original tables: 1,000 paid games
    -> Explicit content screening: 259 excluded without replacing content

final tables: 741 games and all tags associated
```

| Location | Why it exists |
|------------------------------------|------------------------------------|
| `data/final/` | The files to use for EDA, figures, and the app |
| `data/supporting/` | Original tables, sampling frame/order, collection audit, and content-screen decisions |
| `data/source/snapshots.zip` | Saved responses/projections with timestamps, parameters, and file hashes; read directly without extracting |
| `data/archive/` | Results from retired experiments; not inputs to the main analysis |
| `archive/` | Old pilot, search-crawl, historical-player code, and their tests; retained for reference |
| [docs/data_acquisition.md](docs/data_acquisition.md) | Detailed sources, decisions, problems, and verification history |
| `docs/assignment/` | Original assignment and proposal PDFs |

Loose caches and backups stay local and are ignored by Git. Original supporting tables can contain mature titles; use the anonymous final tables in presentations.

## Three main files

| File | Responsibility | Main functions |
|------------------------|------------------------|------------------------|
| [acquire.py](src/stat386_final_project/acquire.py) | Read sources and caches; handle pacing, errors, and response checks | `SteamClient.fetch_*` |
| [clean.py](src/stat386_final_project/clean.py) | Parse values, join one game's sources, check tables, and apply content screening | `clean_game`, `validate_tables`, `prepare_safe_tables` |
| [pipeline.py](src/stat386_final_project/pipeline.py) | Put the steps together using the frozen frame and order | `acquire_data`, `prepare_analysis_data` |

`__init__.py` provides simple imports; `__main__.py` connects the two terminal commands to those same functions. The notebooks call the package rather than maintaining another version of the cleaning logic.

``` python
from stat386_final_project import acquire_data, prepare_analysis_data

audit = acquire_data("data")          # Check acquisition; offline by default
summary = prepare_analysis_data("data")  # Rebuild the final analysis files offline
```

## Columns to start with

| Column | Meaning / caution |
|------------------------------------|------------------------------------|
| `appid` | Join key in both tables; do not join on game titles |
| `review_total` | Main popularity measure: reviews under our fixed filters, not sales |
| `review_positive_fraction` | Positive reviews / total reviews; blank when there are no reviews |
| `base_price_usd` | Current undiscounted US price, not launch price |
| `days_since_release` | Age at the original collection date |
| `tag` | Community tag; games can belong to several tag groups |
| `owners_lower`, `owners_upper` | SteamSpy ownership estimate bounds; not exact purchases |
| `players_current` | One timestamped online-player count; not historical retention |

The dictionary defines every exported column, including source timestamps and quality flags. Standard-library CSV readers return strings. Handle blanks before converting numeric columns for arithmetic.

## Important Notes

- Keep genuine zeros - Blank/unknown values are different from zero.
- Keep all returned tags
- Tag weights differ by provider so it's important to remember that you don't assume SteamSpy votes and Store tag counts to be interchangeable
- A game can appear in several tag groups - the tag table is not 11,688 independent games
- The content policy excludes flagged mature content and restricted tags or titles; uncertain cases are held for review
- Associations and not causations
- The original 1,000-game sample and the screened 741-game analysis group have different scopes
- Change preparation rules in code and rerun cleaning; do not hand-edit the CSVs or source archive

## What is Retired

Historical concurrency could not be obtained, but please give a shot at it if you can because I am curious if it is possible. We obtained monthly history for 93 original games, and coverage favored popular games. That collection covers 59 screened games. Those results and scripts are preserved, but neither main notebook depends on them.

For the next stage, load the two final CSVs, inspect review-count distributions, and compare tags while accounting for price, release age, and group sizes.

## Next Steps in the Project

More data for individual games could be added to the dataset (found in `data/final`). For instance, average playtime of game per user, metacritic score, singleplayer/multiplayer/coop, game age in days (easier calculation), or estimated gross revenue (owners X game default price) (that one could be problematic because of free sales).

Here are the things that should be accomplished next:

- Refine Data Acquisition and Quality, removing unnecessary columns if present and stuff like that

- Add any more useful data to the CSV's that is necessary/important/useful to include

- Complete EDA and reusable analysis functions

- Support the package creation

- Build and Deploy Streamlit App

- Finish the website, report, documentation, and web tutorial

Most of the important information is found in the root and final directory, but I included other files for analysis context. I hope this is helpful!