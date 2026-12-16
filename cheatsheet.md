# Project cheatsheet

Alright teammates, here is where to start with the new data!

## Use these files

| File | What it has |
|---|---|
| [games2.csv](data/final/games2.csv) | One row per game: names, prices, reviews, ownership estimates, and more |
| [game_tags2.csv](data/final/game_tags2.csv) | Each game's tags; join using `appid` |
| [data_dictionary2.json](data/final/data_dictionary2.json) | What every column means |

We collected **10,000 eligible games**. After the classroom content screen,
we have **7,276 games** and **115,071 game-tag rows** to analyze.
The original November files are still there. The new ones end in `2`.

## Open the project

Run this from the project folder:

```powershell
uv sync
```

Select the project's `.venv` Python kernel in your notebook editor. Then:

1. [acquire.ipynb](acquire.ipynb) explains the sources and checks the saved collection.
2. [clean.ipynb](clean.ipynb) rebuilds and checks the cleaned data.
3. Use the new CSVs for EDA. We do not need to scrape everything again.

To load the new data in Python:

```python
from stat386_final_project import load_final_data

games, tags = load_final_data("data", version=2)
```

`version=1` still loads the original data. Do not combine the two collections;
they contain overlapping games measured at different times.

## What is new?

We added `reviews_first_90_days` and its collection timestamp. This counts
currently available Steam-purchase reviews created in the first 90 UTC days
from the listed release date. It gives us another popularity measure to compare.
It is not a player-retention measure or an exact historical sales count.

## Where the code is

- `acquire.py`: makes API requests and reads saved responses.
- `collect2.py`: uses `acquire.py` to collect the larger sample, save progress, and rebuild it.
- `clean.py`: cleans records and applies the classroom content screen.
- `pipeline.py`: builds sampling frames and keeps the original workflow working.
- `features.py` and `viz.py`: Andrew's analysis and plotting functions. The loader now accepts `version=2`.

The saved responses are in `data/source/snapshots2.zip`. The collection record
is `data/supporting/collection2.json`. Keep both so we can reproduce the data.
The before-screening CSVs can be rebuilt; they do not need to be uploaded separately.

## Things to remember

- Reviews measure popularity here, not sales. Ownership is an estimated range.
- Blank means unavailable; a real zero stays zero.
- Keep all returned tags. Several tag rows can belong to the same game.
- Current player counts are snapshots. Historical player coverage was too limited for the main study.
- The content screen helps, but check titles and tags before presenting them.
- Change cleaning code and rerun it rather than hand-editing CSVs.

## What's next?

- Explore the new data and make useful figures.
- Compare tags while accounting for game age, price, and group sizes.
- Build the Streamlit app.
- Finish the report, website, package documentation, and tutorial.

The longer acquisition history is in [docs/data_acquisition.md](docs/data_acquisition.md)
if you need the sources, problems we ran into, or collection details.
