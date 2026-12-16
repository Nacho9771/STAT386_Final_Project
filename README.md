# Indie games, more like (W)Indie games

## A Data Analysis of Indie Games on Steam

[Project website](https://nacho9771.github.io/STAT386_Final_Project/) | [Streamlit app](https://stat386finalproject-dqy2rrbgnpm4ffbueappvjb.streamlit.app/)

**For teammates: start with [cheatsheet.md](cheatsheet.md).** It identifies the final files, the two-step workflow, and the archived experiments.

Guiding question: Among paid, content-screened Indie games released on Steam from 2020-2025, how are community tags associated with review-based popularity, accounting for release age and current undiscounted price?

------------------------------------------------------------------------

## API information

Documentation and links:

[Steam review API](https://partner.steamgames.com/doc/webapi/IUserReviewsService)

[SteamSpy API](https://steamspy.com/api.php)

------------------------------------------------------------------------

## Key Observations

- SteamSPY Ownership can also be defines as bundles, gifts, promotions (with steep discounts), and externally purchased keys. Basically a complete catalog of copies owned.

- Players should include categories, like:

  - Concurrent players
  - Lifetime Unique Players
  - Recent unique players

- Be cognisant of game type; short story games naturally do not have much retention but can still be considered a success (reason as to why success is not an optimal metric to go off of)

- No causation, only associations between data (there can exist lurking variables)

## Additional Questions and Conclusions

While reseraching our question of interest, we found many other questions that can be answered through our data analysis. These questions are listed below and can be considered with our results.

- Among paid Indie Steam games released from 2020–2025, which user tags are associated with greater review-based popularity, accounting for release age and current undiscounted price? All returned tags are retained, without a frequency cutoff.

- How do available playtime or concurrent-player measures differ across those tag groups?

------------------------------------------------------------------------

We are studying associations between community tags and popularity among paid Indie games released on Steam from 2020–2025. Ownership estimates are not exact sales, and current player counts are snapshots rather than retention histories.

Collection 2 contains **10,000 eligible games before content screening**. The final tables contain **7,276 games**, **115,071 game-tag rows**, and **458 returned tag labels** (452 after the loader combines six spelling variants). Our original 1,000-game collection and its 741 screened games are still saved separately. We keep all returned tags for included games. We sampled individual app IDs from a frozen reference catalog covering many developers.

## Run the project

``` powershell
uv sync
```

Select the project Python environment in your notebook editor, then use:

1.  [acquire.ipynb](acquire.ipynb) to check Collection 2, the sources, and the saved archive. It leaves the cleaned CSVs unchanged.
2.  [clean.ipynb](clean.ipynb) to rebuild Collection 2 in a temporary folder, compare the outputs, and load the new analysis tables. The historical-player experiment is archived and is not part of the main workflow.

Both notebooks default to the saved collection without network requests. The reusable implementation stays in the course-style package under `src/stat386_final_project/`. It uses pandas, NumPy, and matplotlib. `uv sync` also installs the notebook tools; select this project’s `.venv` kernel.

To rebuild Collection 2 from its saved archive:

``` powershell
uv run python -m stat386_final_project.collect2 --offline
uv run python -m unittest discover -s tests -v
```

## Data and documentation

Use [games2.csv](data/final/games2.csv) and [game_tags2.csv](data/final/game_tags2.csv) for the expanded analysis. These are the content-screened subset, with original game titles and descriptive metadata. [collection2.json](data/supporting/collection2.json) records collection and screening outcomes. The full original research inputs remain in `data/supporting/`; they can contain mature titles and tags and are not presentation exports. Definitions for the new columns are in [data_dictionary2.json](data/final/data_dictionary2.json). Use `load_final_data(version=2)` for these files, or `version=1` for the original data.

[snapshots2.zip](data/source/snapshots2.zip) contains 55,221 saved response records and projections, with timestamps and a manifest of file hashes. The original `snapshots.zip` is preserved. The workflow reads it directly without extracting thousands of files. Loose caches, private response bodies, the large upstream catalog, and local backups stay on the collecting computer and are ignored by Git.

[docs/data_acquisition.md](docs/data_acquisition.md) explains the sources, failed approaches, sampling changes, cleaning choices, limitations, and verification in detail.

## Using the package

The code and study data are separate. From this repository's folder:

```python
from stat386_final_project import load_final_data

games, tags = load_final_data("data", version=2)
```

For a new live collection, `collect_games` accepts a separate output folder, release-date bounds, sample size, seed, and early-review window. Its docstring explains the inputs. We do not need a new collection to start analyzing the saved data.

## Codebase glossary

Alright teammates, this section tells you where everything is! The Python notebooks explain the workflow, and the package contains the reusable functions they call. Using one implementation keeps notebook and terminal runs consistent.

| File / folder | What it does |
|------------------------------------|------------------------------------|
| `acquire.ipynb` | First notebook: sampling frame, source examples, acquisition audit. It leaves prepared CSVs unchanged. |
| `clean.ipynb` | Second notebook: Collection 2 reproduction, joins, and checks for the final analysis files. |
| `src/stat386_final_project/acquire.py` | HTTP requests, request pacing, cache/archive lookup, response identity checks, review totals, and Store tag extraction. The older 25-game pilot is preserved separately in `archive/pilot.py`. |
| `src/stat386_final_project/collect2.py` | Collection 2 and isolated custom collections, checkpoints, audits, and archive replay. |
| `src/stat386_final_project/pipeline.py` | Pinned catalog/header repair, eligibility order, 1,000-game collection, audit checkpoints, and archive creation. |
| `src/stat386_final_project/clean.py` | Date/price/ownership parsing, one-game joins, validation, CSV writing, and classroom content screening. |
| `archive/history.py` | Archived monthly-concurrency experiment; not used by the main workflow. |
| `src/stat386_final_project/__init__.py` | Package entry point and convenient imports. Most functions live in the other files. |
| `tests/test_acquisition.py` | Tests for API responses, failures, caching, tags, and cleaning. |
| `tests/test_pipeline.py` | Tests for the frame, frozen random order, partial runs, and archive reproduction. |
| `tests/test_screening.py` | Tests for content exclusions and missing evidence. Archived-experiment tests are under `archive/tests/`. |
| `data/source/snapshots.zip` | Source envelopes/projections plus a hash manifest. Read directly; do not unpack or manually edit it. |
| `data/supporting/sampling_frame.json` / `.csv` | All reference candidates and their date/Indie evidence. Frame provenance is in the JSON. |
| `data/supporting/selection_order.json` | Seed and fixed ID permutation. Prevents reruns from quietly changing the sample. |
| `data/supporting/study_validation.json` | Original collection audit, exclusions, source failures, validation, and original CSV hashes. |
| `data/archive/search_frame_attempt.json` | Why the incomplete Steam-search crawl was abandoned for selection. |
| `data/supporting/study_games.csv` / `study_game_tags.csv` | Full original 1,000-game research dataset; use the screened copies for presentations. |
| `data/supporting/data_dictionary.json` | Original columns, units, and missing-value conventions. |
| `data/final/` | The two final CSVs and their data dictionary; screening audits are in `data/supporting/`. |
| `data/archive/player_history/` | Numeric monthly concurrency, post-peak comparisons, and source-coverage audit. No game titles or images. |
| `data/raw/`, `data/source_summaries/`, `data/external/`, `data/archive/pilot/` | Ignored local responses, projections, the large upstream CSV, and old pilot outputs. Teammates do not need these loose files. |
| `local_backups/` | Ignored local backups. Not part of the team's workflow. |
| `pyproject.toml`, `uv.lock`, `.python-version` | Package setup, reproducible environment, and Python version. Use `uv sync`. |
| `.gitignore` | Keeps caches, environment files, private raw bodies, and intermediate outputs out of commits. |
| `docs/assignment/` | Assignment and proposal context; they are not executable workflow instructions. |
| `archive/test.py` | Original standalone file; not the test suite. Run `unittest discover` to check the project. |

### Functions in .py Files

| Function | Input -\> result |
|------------------------------------|------------------------------------|
| `SteamClient.fetch_*` (`acquire.py`) | App ID -\> response payload, original collection time, source path, offline = no network |
| `build_frame` (`pipeline.py`) | Pinned reference -\> saved candidate frame. A complete saved frame is reused |
| `collect_study` (`pipeline.py`) | Frame/order/responses -\> audit. `prepare=False` collects/screens; `prepare=True` also writes original tables |
| `bundle_snapshots` (`pipeline.py`) | Permitted local envelopes/projections -\> verified archive. Never removes originals |
| `clean_game` (`clean.py`) | One app's source responses -\> game row, all returned tags, or an exclusion reason |
| `validate_tables` (`clean.py`) | Joined rows -\> cardinality, count, price, date, and missingness checks |
| `screen_content`, `prepare_safe_tables` (`clean.py`) | Saved metadata/tags -\> decisions and descriptive classroom exports. |
| `parse_monthly`, `collect_history` (`history.py`) | Saved/public monthly tables -\> numerical monthly rows and coverage. |
| `post_peak` (`history.py`) | Monthly series -\> comparisons 1, 2, 3, 6, and 12 calendar months after the observed peak month. |

### Column Meanings

- **`appid`** is the join primary key
- **`Owners`** are uncertain ownership ranges, including gifts and keys (not exact sales)
- **`review_total`** counts reviews under fixed purchase/language/off-topic filters but not all buyers
- **`players_current`** counts people online at one collection time. It is not daily unique players
- **`average_ccu` / `peak_ccu`** summarize simultaneous players within a completed calendar month
- **`average_ccu_ratio`** divides the later month's average CCU by the peak month's average CCU; **`peak_ccu_ratio`** compares monthly peaks. Neither follows the same individuals
- **`Blank`** means unknown/unavailable or an undefined ratio. An observed zero stays zero
- **`status`** distinguishes an observed comparison, a missing completed month, a future/incomplete follow-up month, and unavailable history
- **`collected_at`** tells us when a source was observed. The historical `month` tells us the period it describes

### Getting rid of \[Redacted\] Content

The screen excludes Store descriptor IDs 1–5, which covers general mature content that would probably not be approved by BYU, plus restricted community tags and title terms. Missing or unfamiliar content evidence is held for review and not automatically accepted. This is intentionally broader than excluding only explicit sexual games, because there are some choice graphic games as well. The constants and decision function are in the file `clean.py` if you're interested in looking at it.

The screen retains 7,276 of Collection 2’s 10,000 eligible games, and 741 of the original 1,000 games. We do not replace excluded games, erase their original records, or pretend the smaller group represents the full sample. All returned tags for included games remain available. Original titles, developer and publisher names, genres, and release dates are retained in the final game table. The `steam_store_url` column links each game to its Store page. No artwork, videos, or descriptions are displayed. Automated labels cannot guarantee suitability, so inspect the final presentation outputs too.

### Historical player counts by month - Issue Ridden

[Steam's public current-player API](https://partner.steamgames.com/doc/webapi/ISteamUserStats) supplies a snapshot, but does not provide a retroactive daily unique-player series for these games. Summing concurrency readings would double-count people. True per-game daily unique users would need an appropriately documented source, usually publisher-side analytics; we have not obtained that data.

[Steam Charts](https://steamcharts.com/about) publishes sampled monthly averages and peaks, so I pulled from that to get the calendar counts for the games. This offers another possible question for us to answer in our analysis:

"among screened games with sufficient history, how does average/peak concurrency change 1, 2, 3, 6, or 12 calendar months after the highest observed monthly peak?"

We cannot turn a peak month into an exact peak date, or monthly data into daily observations. Some other notable observations is that tracking may start late and the peak may occur after an update rather than launch.

The collector keeps the exact original app IDs and reports missing coverage. It excludes rolling/current months, chooses the earliest tied peak month, leaves missing months blank, and labels future follow-up as `not_yet_observable`. Zero baselines have blank ratios. Always report the number of usable games for each offset and compare covered/uncovered games before drawing conclusions. This is activity persistence, not individual-player retention or a causal measure of tag effects.

``` powershell
# Rebuild the classroom exports from saved original data.
uv run python -c "from stat386_final_project.clean import prepare_safe_tables; print(prepare_safe_tables())"

# Replay whatever history has actually been saved; no requests.
uv run python -m stat386_final_project.history

# Source feasibility pilot only; 403/429 or repeated failures stop collection.
uv run python -m stat386_final_project.history --online --limit 25
```

[SteamDB's FAQ](https://steamdb.info/faq/) explicitly disallows coursework scraping so that posed a problem. A licensed data provider could be evaluated separately for daily coverage of these exact IDs, price, and redistribution rights; no subscription or paid access has been purchased.

Current historical coverage: 167 completed-month observations across four original games, with one further game returning no completed months. One of the hiccups we ran into is that seven game pages returned HTTP 500, and for this pilot the other 988 IDs have not been collected. Three higher-review games were source controls, not a random history subsample. Only three screened classroom games currently have usable post-peak comparisons. These results demonstrate the pipeline and cannot support tag comparisons yet.

**NOTE**: This means I tried many different ways to create historical data and failed due to HTTP 500 requests, so this most viable avenue was not possible with our data. After attempting the sources below I decided to shelf this idea:

| Other inspected historical sources | What it offers / Issues Associated With It (and why it can't be used) |
|--------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [SteamWebAPI player-history documentation](https://www.steamwebapi.com/api/steam/documentation) | A third-party authenticated service documents per-game hourly, daily, and monthly concurrency. Its per-game daily ranges are 90 days or one year; `all` is monthly. Costs money to use |
| [The Game Census open data](https://thegamecensus.com/data) | CC BY 4.0 daily sampled peak CCU for the current top 2,000 games. Does not count daily unique users. No bulk download was added to this project. |
| [Mendeley historical Steam dataset](https://data.mendeley.com/datasets/ycy3sy3vj2/1) | Readings from December 2017 to August 2020 for games selected in 2017. It cannot supply general post-release histories for our 2020–2025 cohort. |

I also tried Gamalytic's API and that requires a monthly subscription. If there are other ways to fetch historical monthly user data, plese look into it and get back to me!