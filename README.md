# Indie games, more like (W)Indie games

## A Data Analysis of Indie Games on Steam

Guiding Question: Can we determine what tags lead to a given indie game having a high amount of sales and high ratio of players to sales?

------------------------------------------------------------------------

## API Information

API Documentation and Links:

Steam Web API https://partner.steamgames.com/doc/webapi/IUserReviewsService

SteamSPY: https://steamspy.com/api.php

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

Our dataset contains **1,000 games**, **14,639 game–tag rows**, and **407 distinct tags**. All returned tags are kept; 88 games have unavailable tags and remain flagged. We randomly screened individual app IDs from a frozen reference catalog covering many developers.

## Run the project

From the repository root:

``` powershell
uv sync
```

Select the project Python environment in your notebook editor, then use:

1.  [acquire.ipynb](acquire.ipynb) to inspect the sources and replay acquisition. It leaves the cleaned CSVs unchanged.
2.  [clean.ipynb](clean.ipynb) to prepare the tables and check joins, missing values, and coverage.

Both notebooks default to the saved collection without network requests. The reusable implementation stays in the course-style package under `src/stat386_final_project/`. It has no third-party runtime dependencies; your notebook editor needs a working Python kernel.

The same workflow can run from the terminal:

``` powershell
uv run python -m stat386_final_project.study --stage collect --target 1000 --offline --acquire-only
uv run python -m stat386_final_project.study --stage collect --target 1000 --offline
uv run python -m unittest discover -s tests -v
```

## Data and documentation

The analysis tables are [study_games.csv](data/study/study_games.csv) and [study_game_tags.csv](data/study/study_game_tags.csv). Field definitions are in [data_dictionary.json](data/study/data_dictionary.json). The frozen frame, selection order, and original collection audit are also retained under `data/study/`.

[data/snapshots.zip](data/snapshots.zip) contains 4,685 shareable response snapshots, with a manifest of file hashes. The workflow reads it directly without extracting thousands of files. Loose caches, private response bodies, the large upstream catalog, and local backups stay on the collecting computer and are ignored by Git.

[DATA_ACQUISITION_README.md](DATA_ACQUISITION_README.md) explains the sources, failed approaches, sampling changes, cleaning choices, limitations, and verification in detail.