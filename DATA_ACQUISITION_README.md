# Getting the data for (W)Indie games (hah get it)

This file explains how we built the dataset for our Steam indie-game project, what went wrong along the way, and what the finished data tells us analysts. The collection of this data was completed on November 21, 2026.

We ended up with 1,000 eligible games and 14,639 game-tag records, spanning all 72 release months from January 2020 through December 2025. Every retained game has responses from the Store metadata, SteamSpy, review-summary, and current-player endpoints. Community tags are available for 912 games, while the other 88 are still in the dataset with missing-tag flags.

## Focus of the Analysis

Our original question was about what makes an indie game successful on Steam. We narrowed that toward tags, sales, and player activity, but getting the data forced us to be more specific about those terms.

SteamSpy reports estimated ownership ranges. An owner might have bought the game through Steam, activated an outside key, received a gift, or obtained a copy through a promotion. Those estimates also have measurement and freshness problems. We keep the ranges as an approximate popularity measure, with separate lower and upper bounds. We do not turn them into exact sales figures or revenue.

We also found another question worth looking into alongside our main guiding question:

> Among paid Indie-labeled Steam games released from 2020–2025, which user tags are associated with greater review-based popularity, accounting for release age and current undiscounted price?

We also collected the available playtime and concurrency measures so we can explore engagement separately. All returned tags are retained, including rare tags. We did not impose a minimum tag frequency during acquisition or cleaning.

## Data Sources

| Source | Use Cases |
|------------------------------------|------------------------------------|
| [Fronkon Games reference catalog](https://huggingface.co/datasets/FronkonGames/steam-games-dataset/blob/6c21457b9ebf0a6a7f5b91e11281d65d456ea30e/games.csv) | Candidate app IDs, names, listed release dates, and evidence for Indie eligibilitys |
| [Steam Store app details](https://store.steampowered.com/api/appdetails) | Product type, release date, US prices, developers, publishers, and genres |
| [SteamSpy API](https://steamspy.com/api.php) | Ownership ranges, community tags, playtime estimates, and its reported yesterday peak CCU |
| [Steam review API](https://partner.steamgames.com/doc/webapi/IUserReviewsService) | Positive, negative, and total review counts under consistent filters |
| [Steam current-player API](https://partner.steamgames.com/doc/webapi/ISteamUserStats) | Online concurrent players at the time of the request |
| Steam game store pages | Community-tag data when SteamSpy returned no tags |

We joined the game-level information using Steam's `appid`. Titles can be duplicated or changed, so matching on the game name would have been less reliable. The reference catalog supplied the sampling list, and our study prices, reviews, ownership estimates, player counts, and analysis tags came from our own collection. We did not copy the reference catalog's outcome measures into the study tables.

## Initial Data Scraping

Before the main collection, we tested the workflow on a small set of games. We made pilot code that screened 48 candidates and retained 25 eligible games. It produced 351 game–tag rows and 147 distinct tags. Two games had no returned SteamSpy tags.

The pilot helped us check the response formats, app-ID joins, price conversion, date parsing, and handling of zeros. It also exposed several problems with our APIs and web scraping methods that would have been much harder to sort out after collecting thousands of records.

#### Problems

SteamSpy's `tag=Indie` and `genre=Indie` listings returned empty objects during our checks. Individual game details and a 1,000-record bulk catalog page worked. That gave us a usable source for game-level measurements, but left us without a verified full Indie candidate list. The bulk page is ordered by ownership, so we kept it as a diagnostic and did not use that first page to choose the sample. We also found that the older Steam review endpoint returned HTML. Steam's documentation showed us that the latest version was found at `IUserReviewsService/GetAppReviews/v1/`, and the replacement returned the review totals successfully without a key.

For the pilot data scraping, we used five seeded Steam search pages to obtain 250 candidate IDs, shuffled those candidates, and checked eligibility. That was enough to test the code. However, the resulting games were concentrated around a few release-date blocks. We needed a broader sampling list before using the data to investigate tag associations.

## Solutions to Data Acquisition Problems

Our first attempt was to enumerate the full Steam Indie search results. Testing showed that search responses were capped at 100 games, even when we requested more. Steam also rounded offsets to page boundaries, and the ascending release-date sort we tried was not honored. To resolve this, we checked name ordering and exact page offsets instead.

The crawl reached roughly 3,000 unique IDs before Steam returned HTTP 429 (too many requests). The collector stopped after its bounded retries and preserved the completed responses. Because the data acquisition was halted by an error, those partial search results were not used to select the main study sample. The attempt is recorded in [search_frame_attempt.json](data/study/search_frame_attempt.json).

Instead of our failed initial method, we chose a versioned public catalog maintained by Fronkon Games. Fronkon is a company that maintains the catalogs, where the catalog covers games from many developers and publishers. There is no developer or publisher restriction in our sampling code. Within our candidate frame, the reference data contain 34,930 distinct nonempty developer-name fields and 32,274 publisher-name fields. A field can contain more than one company name, so these are name-field counts rather than verified counts of separate studios.

We pinned a specific catalog revision and verified the downloaded CSV against its SHA-256 checksum. Its file publication date is June 20, 2026. The actual CSV contains 125,855 unique app IDs, which is fewer than the larger number advertised on the dataset card. We used the counts from the file itself.

There was also a formatting problem in the CSV: the header joined `Discount` and `DLC count` into `DiscountDLC count`, although the records contained separate values. That would shift later fields, including genres and tags, if we accepted the header as written. The code repairs that specific header and checks every record against the corrected field count. The original file is preserved locally.

From this catalog, we built a frame of 47,515 different Indie candidates with listed release dates in 2020–2025. The frame-building rule also retains unknown reference dates for live Store screening, so the resulting frame had candidates in all six years shown below.

| Release year | Reference candidates | Retained games |
|--------------|---------------------:|---------------:|
| 2020         |                5,881 |            127 |
| 2021         |                5,654 |            133 |
| 2022         |                5,899 |            129 |
| 2023         |                6,643 |            142 |
| 2024         |                9,660 |            189 |
| 2025         |               13,778 |            280 |
| **Total**    |           **47,515** |      **1,000** |

Community Indie tags identified 27,347 candidates. Another 20,168 had no reference tags and used the reference Indie genre as a labeled fallback. We preserved that distinction in `frame_indie_basis`, so we can later check whether the results change when we focus on the community-tag group. Live Store metadata checks the genre fallback during collection.

The code sorts the candidate IDs, applies a random permutation using seed 386 (ha), and saves the full selection order. It then screens games in that order until it retains 1,000 eligible games. We did not choose games based on their review counts, ownership estimates, or concurrent players, and we did not force equal counts across release years.

This addresses the pilot's release-date clustering. It also gives us a defined population for the project: eligible games covered by this reference catalog. Games missing from the catalog, delisted games, and games labeled differently can still be underrepresented. Randomizing the IDs cannot repair those underlying coverage gaps.

## Collecting the main sample

For each candidate, the collector first checks the live Store metadata. The main cohort requires a released game, a Store release date in 2020–2025, paid status, and a known positive base price in USD. DLC, demos, soundtracks, and other product types fail the product-type check. A temporary discount to zero can still qualify when the game has a positive base price and is not marked free-to-play.

After that screening, the collector requests SteamSpy details, review totals, and current players. It validates app identity where the response provides it. Source failures are logged separately from eligibility exclusions.

This is a table representing the total counts of games on our main run:

| Outcome                                                      | Games |
|--------------------------------------------------------------|------:|
| Retained                                                     | 1,000 |
| Excluded as free-to-play                                     |   221 |
| Excluded because the live release date was outside 2020–2025 |    18 |
| Excluded because price was unknown                           |    10 |
| Store metadata unavailable                                   |     6 |

The six unavailable Store records remain in the audit. They were not recorded as games with zero reviews, zero players, or a zero price. Continuing down the frozen order allowed us to reach the planned sample size, but unavailable records remain a possible source of nonresponse bias.

Review totals use the same filters for every game: all languages, Steam purchases, both positive and negative reviews, and off-topic activity filtered out. We retain the positive and negative counts as well as the total. There are 123 actual zero-review games in the finished sample. Their positive-review fraction is missing because there is no denominator.

## Validating Game Tags

Some valid SteamSpy game responses had empty tag data, including responses for games with substantial review counts. Leaving all of those games without predictors would have weakened any potential tag analysis.

We checked Steam's own store pages and found an app-specific community-tag JSON array in the `InitAppTagModal` block. Our fallback code locates that block, verifies the app ID in the call, and parses the JSON. Pages without the expected block remain unavailable.

The final tag coverage is:

| Tag source           | Games |
|----------------------|------:|
| SteamSpy             |   653 |
| Steam Store fallback |   259 |
| Tags unavailable     |    88 |

All returned tags are kept. The table records the source and collection time, plus Store tag IDs where available. Source-reported counts and weights have a `count_kind` field because SteamSpy votes and Store tag counts should not automatically be treated as interchangeable.

The 88 games with missing tags stay in the game table with explicit flags. In later analysis, we need to treat those tags as unknown rather than assume that every possible tag is absent. We also cannot guarantee that either provider returns every tag ever applied to a game.

## Cleaning and keeping track of what changed

All preparation is performed in code. Raw responses are saved before their values are used in the analysis tables.

- Dates are parsed into ISO format, with unparseable dates recorded as exclusion reasons. Game age is calculated relative to the original Store collection date, so an offline rebuild does not make every game older.
- Prices are converted from cents to dollars. Current base price and discounted price are separate fields. Neither is a historical launch price.
- Ownership ranges retain their original text and separate lower and upper bounds. We do not replace an interval with a supposedly exact midpoint.
- Genuine zeros remain zeros. Failed requests and unavailable measurements remain missing or explicitly flagged.
- Developer and publisher names are retained as lists. Their normalized name-set match is only a self-publishing indicator, not proof of independence. Two records with missing names were corrected to have an unknown match indicator instead of `False`.
- The game table has one row per `appid`. The tag table has one row per returned game–tag pair. Tags do not increase the number of independent game observations.
- Duplicate IDs, duplicate game–tag pairs, unmatched tags, lost tag rows, inconsistent review totals, invalid price ordering, and negative game ages are checked during validation.

Two implementation issues also surfaced during testing. Non-English game titles initially caused a Windows console encoding error, which was fixed without changing the saved data. Later, an unavailable app ID containing the digits `429` was accidentally classified as a rate-limit response. Rate-limit detection was changed to use the actual HTTP status. The saved request history allowed collection to resume after these fixes.

## Request pacing, saved responses, and sharing

The client uses request spacing, timeouts, and bounded retries. Completed responses are cached, and normal reruns reuse them. SteamSpy responses younger than 24 hours are reused even when refreshing, following its published API guidance. The main run saves progress every ten retained games.

Independent providers can respond concurrently. Requests to the same host are serialized and paced with a shared lock. An HTTP 429 stops collection with progress saved. Permission denials are not treated as transient network failures to retry repeatedly.

We checked the [Store robots guidance](https://store.steampowered.com/robots.txt), [Steam Web API terms](https://steamcommunity.com/dev/apiterms), and [SteamSpy API documentation](https://steamspy.com/api.php). The checked Store robots file did not disallow the search or app-detail paths we used. SteamSpy's robots file returned HTTP 403, while its public API documentation supplied the endpoint and pacing guidance. Robots guidance alone does not grant redistribution rights; source restrictions still matter.

Full review responses and Store HTML can contain reviewer records. Those raw folders are excluded from Git. Shareable projections preserve the exact review-summary or tag-array data needed for our tables, without publishing the individual reviewer records. The large upstream catalog CSV is also excluded from Git; its pinned URL and checksum are recorded in the frame.

## Files and how to reproduce the work

The main results are under `data/study/`:

| File | Contents |
|------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [study_games.csv](data/study/study_games.csv) | The 1,000 retained games and their measurements |
| [study_game_tags.csv](data/study/study_game_tags.csv) | The 14,639 game–tag records |
| [sampling_frame.json](data/study/sampling_frame.json) and [sampling_frame.csv](data/study/sampling_frame.csv) | Candidate IDs, release dates, Indie evidence, and frame provenance |
| [selection_order.json](data/study/selection_order.json) | The frozen random ID order and seed |
| [study_validation.json](data/study/study_validation.json) | Collection counts, exclusions, failures, source times, validation, and verification hashes |
| [data_dictionary.json](data/study/data_dictionary.json) | Field definitions, units, and missing-value conventions |

The earlier pilot remains locally under `data/processed/`. Original API responses remain under `data/raw/`, and review/tag projections remain under `data/source_summaries/`. These loose files are ignored by Git.

For sharing, we bundled 4,685 permitted response snapshots into [data/snapshots.zip](data/snapshots.zip), about 7.7 MB. The archive preserves each original response envelope, including its URL, request parameters, collection time, and payload. Its `MANIFEST.json` lists every member's byte count and SHA-256 hash. The bundler checked every archived file against its original bytes and checked ZIP integrity. Full review bodies, full Store HTML, failure bodies, and the large upstream catalog are excluded; the exact aggregate review summaries and extracted tag arrays are included instead.

The client reads the archive directly, verifies each response hash when loading, and does not extract it. Newer loose responses can still be used when collecting new data. We preserved all loose originals and made a verified local backup of the code, notebooks, documentation, and key outputs before reorganizing. Backups and generated diagnostic reports are ignored, so these do not add thousands of files to a teammate's checkout.

The code is split by responsibility:

- [acquire.py](src/stat386_final_project/acquire.py) handles requests, snapshots, caching, and source-specific parsing.
- [clean.py](src/stat386_final_project/clean.py) handles eligibility, preparation, table output, and validation.
- [study.py](src/stat386_final_project/study.py) builds the reference frame and runs the main sample collection.
- [acquire.ipynb](acquire.ipynb) inspects the saved sources and replays acquisition without writing cleaned CSVs.
- [clean.ipynb](clean.ipynb) prepares the analysis tables offline and validates joins, missingness, and coverage.

Eligibility screening still happens during acquisition, since we must decide which games enter the sample. Writing the prepared analysis tables is a separate step in the cleaning notebook.

From the repository root:

``` powershell
uv sync

# Reuse the frozen frame, or build it if it is absent.
uv run python -m stat386_final_project.study --stage frame

# Replay acquisition without writing prepared tables.
uv run python -m stat386_final_project.study --stage collect --target 1000 --offline --acquire-only

# Rebuild the completed study from saved data without network requests.
uv run python -m stat386_final_project.study --stage collect --target 1000 --offline

# Run the tests.
uv run python -m unittest discover -s tests -v
```

The package has no third-party runtime dependencies. CSV list columns contain JSON arrays, and missing numeric values are blank.

Verification passed all 26 tests and all eight code cells across the two notebooks, with network access blocked. We also built and installed the package in an isolated environment, copied only the snapshot archive, frozen frame, selection order, and original collection audit into a fresh temporary data directory, and ran acquisition and cleaning there. Acquisition did not create prepared CSVs; cleaning reproduced both original CSVs byte-for-byte with zero network requests. No private raw responses, loose caches, or upstream catalog download were needed. Every archived snapshot was checked against its still-present loose original. The verification summary is recorded in `study_validation.json`.

## What we still need to be careful about

The sampling change solves the pilot's page-clustering problem, but our conclusions still depend on catalog coverage, Indie labeling, and measurement availability. The finished sample contains 1,014 distinct normalized developer labels and 967 publisher labels. These are name labels, not verified corporate identities.

[SteamSpy's limitations page](https://steamspy.com/about) warned during collection that some ownership estimates could repeat older values while recovery was underway, so that is important to keep in mind with our study. In our sample, 991 games report zero for the available recent-playtime measures, so playtime zeros need particularly careful interpretation. A zero current-player reading is also just one observation at one time; 886 games had such a reading during collection.

Another main idea we has was to compare one, two, three, six, and twelve months after a player peak require historical observations. We have collected current online concurrency and SteamSpy's reported yesterday peak. We have not collected an all-time peak series or historical post-peak counts, and we have not calculated retention weights from these snapshots.

The dataset is ready for exploratory analysis of the measurements we actually obtained. Tags can change over time, reviews come from a subset of players, ownership is estimated, and current concurrency varies with collection time - the analysis portion should describe associations and explain those limits.

*Artificial intelligence assisted with acquisition code, cleaning, and automated verification. Group members should review the implementation and be able to explain the methods and outputs before submission.*