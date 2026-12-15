# Getting the data for (W)Indie games (ha, get it?)

## December 12 follow-up: expanding the collection

Collection 2 started with a fresh 200-game pilot and finished December 13
(Mountain time): 12,430 candidates, 10,000 eligible games, and 7,276 screened
games with 115,071 tag rows. Its exports end in `2`; see the new
section in [the cheatsheet](../cheatsheet.md). Original tables remain preserved.
The new game columns record first-90-day review totals and their collection time.

We investigated the concern that failed requests had become zeros. The ignored
failure envelopes contained 850 Steam Charts HTTP-500 attempts (including
repeated attempts), three Steam-search HTTP-429 attempts, three historical-rules
HTTP-404 attempts, and one Store transport failure. These attempt counts differ
from the distinct-game outcomes in the historical coverage audit. All 669 zero
current-player values in the original screened dataset matched the saved
successful player responses. This verifies what the source returned, not the
accuracy of every source measurement. SteamSpy playtime zeros also remain
potentially uninformative estimates.

The client now validates all three review counts and their sum, rejects invalid
player counts, and does not retry HTTP 429. The expansion collector uses paced
requests, a known-positive review control, consecutive-failure stops, and a
per-game resume journal. Completed games are not requested again when resuming.
Failures stay unavailable rather than becoming zero. The saved configuration
separates explicit reuse of old responses from a fresh collection. Custom local
collections now accept release bounds and an early-review window
in their own output folder. The hosted collector remains planned. The `collect_games` docstring explains
the inputs; dates must fit the sampling frame and the pinned catalog coverage.

The ownership concentration is a source limitation: 671 of 741 screened games
have SteamSpy's `0 .. 20,000` interval. We cannot unbin or infer precise sales from
it. First-90-day review counts provide a finer observed review measure while
retaining the original ownership bounds. Substantial AI assistance was used for
this implementation and investigation; new offline tests cover failures,
checkpoint recovery, unchanged original exports, and resumable collection.
The relevant source explanations are [SteamSpy's methodology and limitations](https://steamspy.com/about)
and [Valve's review API, including explicit date bounds](https://partner.steamgames.com/doc/webapi/IUserReviewsService).

The real pilot retained 200 eligible games from 256 candidates and exported 160
screened games. It took 1,188 seconds and 1,134 network requests, with no
SteamSpy, lifetime-review, first-90-day-review, or current-player failures. Six
Store tag blocks were unavailable and two candidates had unavailable Store
metadata; these were recorded separately. All 200 eligible games had the new
review-window measure. The first source bundle contains 1,128 response records
and projections, approximately 1.5 MB. A clean temporary folder rebuilt both
version-2 CSVs byte-for-byte from just that archive, the shared audit/frame, and
the original field definitions, with network access blocked. All original data,
the November source archive, and the existing notebooks retained their hashes.
The updated package also built and imported successfully from an independent
wheel installation. Forty-eight active tests and twelve archived tests passed.

**Current workflow:** see [the cheatsheet](../cheatsheet.md). This file preserves the detailed collection history, including retired experiments. The final analysis uses review-based popularity and the content-screened files in `data/final/`.

This file explains how we built the dataset for our Steam indie-game project, what went wrong along the way, and what the collected data can tell us. The main 1,000-game collection was completed on November 21, 2026. Later historical-player collection and repository changes are documented below.

We ended up with 1,000 eligible games and 14,639 game-tag records, spanning all 72 release months from January 2020 through December 2025. Every retained game has responses from the Store metadata, SteamSpy, review-summary, and current-player endpoints. Community tags are available for 912 games, while the other 88 are still in the dataset with missing-tag flags.

## Focus of the analysis

Our original question was about what makes an indie game successful on Steam. We narrowed that toward tags, sales, and player activity, but getting the data forced us to be more specific about those terms.

SteamSpy reports estimated ownership ranges. An owner might have bought the game through Steam, activated an outside key, received a gift, or obtained a copy through a promotion. Those estimates also have measurement and freshness problems. We keep the ranges as an approximate popularity measure, with separate lower and upper bounds. We do not turn them into exact sales figures or revenue.

Those limitations led to the question we now use for the main analysis:

> Among paid, content-screened Indie games released on Steam from 2020-2025, how are community tags associated with review-based popularity, accounting for release age and current undiscounted price?

We also collected the available playtime and concurrency measures so we can explore engagement separately. All returned tags are retained, including rare tags. We did not impose a minimum tag frequency during acquisition or cleaning.

## Data Sources

| Source | What we used it for |
|---|---|
| [Fronkon Games reference catalog](https://huggingface.co/datasets/FronkonGames/steam-games-dataset/blob/6c21457b9ebf0a6a7f5b91e11281d65d456ea30e/games.csv) | Candidate app IDs, names, listed release dates, and evidence for Indie eligibility |
| [Steam Store app details](https://store.steampowered.com/api/appdetails) | Product type, release date, US prices, developers, publishers, and genres |
| [SteamSpy API](https://steamspy.com/api.php) | Ownership ranges, community tags, playtime estimates, and its reported peak concurrent-player count for the previous day |
| [Steam review API](https://partner.steamgames.com/doc/webapi/IUserReviewsService) | Positive, negative, and total review counts under consistent filters |
| [Steam current-player API](https://partner.steamgames.com/doc/webapi/ISteamUserStats) | Online concurrent players at the time of the request |
| Steam game store pages | Community-tag data when SteamSpy returned no tags |

We joined the game-level information using Steam's `appid`. Titles can be duplicated or changed, so matching on the game name would have been less reliable. The reference catalog supplied the sampling list, and our study prices, reviews, ownership estimates, player counts, and analysis tags came from our own collection. We did not copy the reference catalog's outcome measures into the study tables.

## Initial acquisition pilot

Before the main collection, we tested the workflow on a small set of games. The pilot code screened 48 candidates and retained 25 eligible games. It produced 351 game–tag rows and 147 distinct tags. Two games had no returned SteamSpy tags.

The pilot helped us check the response formats, app-ID joins, price conversion, date parsing, and handling of zeros. It also exposed several problems with our APIs and web scraping methods that would have been much harder to sort out after collecting thousands of records.

### Problems found in the pilot

SteamSpy's `tag=Indie` and `genre=Indie` listings returned empty objects during our checks. Individual game details and a 1,000-record bulk catalog page worked. That gave us a usable source for game-level measurements, but left us without a verified full Indie candidate list. The bulk page is ordered by ownership, so we kept it as a diagnostic and did not use that first page to choose the sample. We also found that the older Steam review endpoint returned HTML. We switched to the documented `IUserReviewsService/GetAppReviews/v1/` endpoint, which returned review totals successfully without a key.

For the pilot data scraping, we used five seeded Steam search pages to obtain 250 candidate IDs, shuffled those candidates, and checked eligibility. That was enough to test the code. However, the resulting games were concentrated around a few release-date blocks. We needed a broader sampling list before using the data to investigate tag associations.

## Addressing the acquisition problems

Our first attempt was to enumerate the full Steam Indie search results. Testing showed that search responses were capped at 100 games, even when we requested more. Steam also rounded offsets to page boundaries, and the ascending release-date sort we tried was not honored. To resolve this, we checked name ordering and exact page offsets instead.

The crawl reached roughly 3,000 unique IDs before Steam returned HTTP 429 (too many requests). The collector stopped after its bounded retries and preserved the completed responses. Because the data acquisition was halted by an error, those partial search results were not used to select the main study sample. The attempt is recorded in [search_frame_attempt.json](../data/archive/search_frame_attempt.json).

We replaced the incomplete search crawl with a versioned public catalog maintained by Fronkon Games. The catalog covers games from many developers and publishers. There is no developer or publisher restriction in our sampling code. Within our candidate frame, the reference data contain 34,930 distinct nonempty developer-name fields and 32,274 publisher-name fields. A field can contain more than one company name, so these are name-field counts rather than verified counts of separate studios.

We pinned a specific catalog revision and verified the downloaded CSV against its SHA-256 checksum. Its file publication date is June 20, 2026. The actual CSV contains 125,855 unique app IDs, which is fewer than the larger number advertised on the dataset card. We used the counts from the file itself.

There was also a formatting problem in the CSV: the header joined `Discount` and `DLC count` into `DiscountDLC count`, although the records contained separate values. That would shift later fields, including genres and tags, if we accepted the header as written. The code repairs that specific header and checks every record against the corrected field count. The original file is preserved locally.

From this catalog, we built a frame of 47,515 different Indie candidates with listed release dates in 2020–2025. The frame-building rule also permits unknown reference dates for live Store screening. The saved frame covers all six release years shown below.

| Release year | Reference candidates | Retained games |
|---|---:|---:|
| 2020         |                5,881 |            127 |
| 2021         |                5,654 |            133 |
| 2022         |                5,899 |            129 |
| 2023         |                6,643 |            142 |
| 2024         |                9,660 |            189 |
| 2025         |               13,778 |            280 |
| **Total**    |           **47,515** |      **1,000** |

Community Indie tags identified 27,347 candidates. Another 20,168 had no reference tags and used the reference Indie genre as a labeled fallback. We preserved that distinction in `frame_indie_basis`, so we can later check whether the results change when we focus on the community-tag group. Live Store metadata checks the genre fallback during collection.

The code sorts the candidate IDs, applies a random permutation using seed 386, and saves the full selection order. It then screens games in that order until it retains 1,000 eligible games. We did not choose games based on their review counts, ownership estimates, or concurrent players, and we did not force equal counts across release years.

This addresses the pilot's release-date clustering. It also gives us a defined population for the project: eligible games covered by this reference catalog. Games missing from the catalog, delisted games, and games labeled differently can still be underrepresented. Randomizing the IDs cannot repair those underlying coverage gaps.

## Collecting the main sample

For each candidate, the collector first checks the live Store metadata. The main cohort requires a released game, a Store release date in 2020–2025, paid status, and a known positive base price in USD. DLC, demos, soundtracks, and other product types fail the product-type check. A temporary discount to zero can still qualify when the game has a positive base price and is not marked free-to-play.

After that screening, the collector requests SteamSpy details, review totals, and current players. It validates app identity where the response provides it. Source failures are logged separately from eligibility exclusions.

The main collection produced the following outcomes:

| Outcome                                                      | Games |
|---|---:|
| Retained                                                     | 1,000 |
| Excluded as free-to-play                                     |   221 |
| Excluded because the live release date was outside 2020–2025 |    18 |
| Excluded because price was unknown                           |    10 |
| Store metadata unavailable                                   |     6 |

The six unavailable Store records remain in the audit. They were not recorded as games with zero reviews, zero players, or a zero price. Continuing down the frozen order allowed us to reach the planned sample size, but unavailable records remain a possible source of nonresponse bias.

Review totals use the same filters for every game: all languages, Steam purchases, both positive and negative reviews, and off-topic activity filtered out. We retain the positive and negative counts as well as the total. There are 123 actual zero-review games in the finished sample. Their positive-review fraction is missing because there is no denominator.

## Validating game tags

Some valid SteamSpy game responses had empty tag data, including responses for games with substantial review counts. Leaving all of those games without predictors would have weakened any potential tag analysis.

We checked Steam's own store pages and found an app-specific community-tag JSON array in the `InitAppTagModal` block. Our fallback code locates that block, verifies the app ID in the call, and parses the JSON. Pages without the expected block remain unavailable.

Tag coverage in the original 1,000-game sample was:

| Tag source           | Games |
|---|---:|
| SteamSpy             |   653 |
| Steam Store fallback |   259 |
| Tags unavailable     |    88 |

All returned tags are kept. The table records the source and collection time, plus Store tag IDs where available. Source-reported counts and weights have a `count_kind` field because SteamSpy votes and Store tag counts should not automatically be treated as interchangeable.

The 88 games with missing tags remain in the original supporting game table with explicit flags. In later analysis, we need to treat those tags as unknown rather than assume that every possible tag is absent. We also cannot guarantee that either provider returns every tag ever applied to a game.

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

The original 1,000-game tables and reproduction records are under `data/supporting/`. The content-screened analysis files are in `data/final/`:

| File | Contents |
|---|---|
| [study_games.csv](../data/supporting/study_games.csv) | The 1,000 retained games and their measurements |
| [study_game_tags.csv](../data/supporting/study_game_tags.csv) | The 14,639 game–tag records |
| [sampling_frame.json](../data/supporting/sampling_frame.json) and [sampling_frame.csv](../data/supporting/sampling_frame.csv) | Candidate IDs, release dates, Indie evidence, and frame provenance |
| [selection_order.json](../data/supporting/selection_order.json) | The frozen random ID order and seed |
| [study_validation.json](../data/supporting/study_validation.json) | Collection counts, exclusions, failures, source times, validation, and verification hashes |
| [data_dictionary.json](../data/supporting/data_dictionary.json) | Field definitions, units, and missing-value conventions |

The earlier pilot remains locally under `data/archive/pilot/`. Original API responses remain under `data/raw/`, and review/tag projections remain under `data/source_summaries/`. These loose files are ignored by Git.

The initial sharing archive bundled 4,685 response snapshots into [data/source/snapshots.zip](../data/source/snapshots.zip), about 7.7 MB at that stage. It was later expanded to 5,685 records, as described under "Full historical collection." The archive preserves each original response envelope, including its URL, request parameters, collection time, and payload. Its `MANIFEST.json` lists every member's byte count and SHA-256 hash. The bundler checked every archived file against its original bytes and checked ZIP integrity. Full review bodies, full Store HTML, failure bodies, and the large upstream catalog are excluded; the exact aggregate review summaries and extracted tag arrays are included instead.

The client reads the archive directly, verifies each response hash when loading, and does not extract it. Newer loose responses can still be used when collecting new data. We preserved all loose originals and made a verified local backup of the code, notebooks, documentation, and key outputs before reorganizing. Backups and generated diagnostic reports are ignored, so these do not add thousands of files to a teammate's checkout.

The code is split by responsibility:

- [acquire.py](../src/stat386_final_project/acquire.py) handles requests, snapshots, caching, and source-specific parsing.
- [clean.py](../src/stat386_final_project/clean.py) handles eligibility, preparation, table output, and validation.
- [pipeline.py](../src/stat386_final_project/pipeline.py) builds the reference frame and runs the main sample collection.
- [acquire.ipynb](../acquire.ipynb) inspects the saved sources and replays acquisition without writing cleaned CSVs.
- [clean.ipynb](../clean.ipynb) prepares the analysis tables offline and validates joins, missingness, and coverage.

Eligibility screening still happens during acquisition, since we must decide which games enter the sample. Writing the prepared analysis tables is a separate step in the cleaning notebook.

From the repository root:

```powershell
uv sync

# Reuse the frozen frame; offline rebuilding requires the local reference CSV if the frame is absent.
uv run python -c "from stat386_final_project import build_frame; build_frame(offline=True)"

# Replay acquisition without writing prepared tables.
uv run python -m stat386_final_project acquire

# Rebuild the completed study from saved data without network requests.
uv run python -m stat386_final_project clean

# Run the tests.
uv run python -m unittest discover -s tests -v
```

The acquisition and preparation package has no third-party runtime dependencies. A notebook editor still needs a working Python kernel. CSV list columns contain JSON arrays, and missing numeric values are blank.

At the initial archive-compaction stage, verification passed 26 tests and eight notebook code cells with network access blocked. The current checks are summarized under "Current repository layout." At that stage, we also built and installed the package in an isolated environment, copied only the snapshot archive, frozen frame, selection order, and original collection audit into a fresh temporary data directory, and ran acquisition and cleaning there. Acquisition did not create prepared CSVs; cleaning reproduced both original CSVs byte-for-byte with zero network requests. No private raw responses, loose caches, or upstream catalog download were needed. Every archived snapshot was checked against its still-present loose original. The verification summary is recorded in `study_validation.json`.

## What we still need to be careful about

### Initial follow-up: classroom screening and historical concurrency

We added a codebase key to the main README so teammates can find each file, function, and output without creating another instruction document. The cleaning notebook reproduces the original CSVs first, then screens the saved Store metadata and tags before displaying any game records.

The classroom policy excludes Store content descriptors 1–5, restricted tags, and restricted title terms. This covers general mature content and graphic violence as well as sexual content, so it is a conservative presentation choice rather than a claim that every excluded game is explicit. Missing or unfamiliar evidence is held for review. The content screen retained 741 games and excluded 259, leaving 11,688 game-tag rows. Reason counts overlap when more than one rule applies. The screen made no network requests, did not replace games, and did not change the original source tables. In the earlier export, anonymous labels replaced titles and company-name columns were omitted. The descriptive fields have since been restored for included games, as described under "Descriptive final exports." The decision audit contains app IDs and reason codes only. Automated screening still needs final presentation review.

The population for classroom analysis is therefore a screened subset of our original cohort. We must disclose that restriction, keep all returned tags within the included subset, and avoid presenting 741 games as though they were the original 1,000-game sample. The original research inputs may still contain mature titles and tags; they are retained for provenance, not shown by the analysis notebook.

For historical activity, we distinguished simultaneous players from daily unique users. [Valve's documented endpoint](https://partner.steamgames.com/doc/webapi/ISteamUserStats) returns players active now. Summing those readings would count some people repeatedly. [Steam Charts](https://steamcharts.com/about) publishes a calendar-month table of sampled averages and peaks, so we implemented monthly comparisons rather than invent daily counts or exact peak dates.

We started a seeded 25-ID feasibility pilot, but repeated HTTP 500 responses made expanding collection inappropriate. Nine outcomes were saved before stopping: seven errors, one game with 16 completed months, and one with no completed months. Three higher-review games from the same original cohort were then checked as source controls; they returned another 151 completed-month observations. These controls establish that the source and parser can work, not that coverage is representative. At that stage, the 12 recorded outcomes supplied 167 monthly rows for four games. Three of those games passed the classroom screen, and 988 original IDs remained uncollected. The coverage audit keeps failed requests separate from genuinely empty histories and uncollected IDs.

The first version of the historical collector parsed the public monthly table, verified IDs, preserved zeros, excluded rolling and current months, and stopped after repeated failures. The later version, now in `archive/history.py`, used two-second request spacing and working-page checks during the full pass described below. The highest observed monthly peak defines the baseline; the earliest month wins ties, and the tie count is retained. Calendar-month offsets are 1, 2, 3, 6, and 12. Missing completed months, incomplete/future follow-up, unavailable history, and undefined ratios remain distinct. A peak may occur in Early Access or after a later update; it is not necessarily launch. These are concurrency ratios, not evidence that the same individuals kept playing.

Historical outputs contain IDs, months, numeric measures, provenance, and comparison statuses, without titles or images. Small numerical projections are added to the existing snapshot archive; full Steam Charts HTML stays ignored locally. This preserves the single-archive workflow. The archive manifest now has additional historical members, so the earlier archive size/count describes the original acquisition bundle rather than its expanded version.

At this initial follow-up stage, the expanded archive had 4,690 records listed in its manifest and was 7,693,842 bytes. We kept a local copy of the previous archive before rebuilding it. Follow-up verification passed 33 tests and all ten code cells across the two notebooks with network access blocked. A freshly installed wheel reproduced the original CSV hashes, all 741 classroom games and 11,688 tag rows, and the 167 historical monthly observations from the archive and shared audit metadata alone. The new classroom and historical CSVs were byte-identical to the working-copy exports. No loose cache files were extracted, and the original source CSVs remained unchanged. The original archive verification in `study_validation.json` describes the earlier acquisition bundle; the additional historical members do not change those original data hashes.

[SteamDB](https://steamdb.info/faq/) disallows this type of coursework scraping. The README records other potential sources and their limits: SteamWebAPI requires authenticated third-party access; The Game Census offers licensed daily sampled peaks for a top-2,000 subset; the Mendeley archive ends in 2020 and selects older games. At that stage, we had not purchased access, acquired daily unique-player data, or completed historical collection for the cohort. The full follow-up pass below records what was subsequently available; no paid access or daily unique-player data was acquired.

### Full historical collection

After checking the failed pages against a working control, we changed the collector so a game-specific HTTP 500 would not end the entire run. We kept the same original 1,000 app IDs and saved one outcome for each. Requests were made sequentially with at least two seconds between responses and the next request. There were no automatic retries for individual games. Failed outcomes were cached too, so restarting did not repeatedly request unavailable pages. Periodic checks of a known working game still stopped collection if the source itself failed, and HTTP 400/401/403/429 responses stopped the run immediately.

The full pass checked all 1,000 games. We collected 2,437 completed-month observations for 93 games. Another 80 pages had no completed monthly rows, and 827 returned HTTP 500. Those errors mean unavailable measurements, not zero players or proof that a game was never tracked. The full run made 1,018 network requests, including access-rule and control checks. All 44 control checks succeeded. The trailing-slash URL diagnostic did not resolve the tested failing page, so changing request format was not a general fix.

Our monthly-history collection covers 59 of the 741 classroom games. The number of games with a defined average-CCU ratio is 48 at one month, 45 at two months, 43 at three months, 37 at six months, and 32 at twelve months. These are different denominators, not five equally sized groups. Zero baselines leave ratios undefined; observed later zeros remain zero.

Coverage is clearly related to popularity: 28 of the 34 games with at least 1,000 reviews have history, compared with only 1 of the 123 games with zero reviews under our fixed review filters. The coverage report also breaks results down by release year. We can explore historical patterns within the covered games, but should not present that subset as representative of the full cohort or use it to claim which tags cause sustained activity. The review-based question remains available across the larger classroom dataset.

We also inspected the public chart JSON referenced by a working page and its first-party plotting script. For the tested game, 2020 through 2025 each had twelve graph points, and their values matched monthly peaks. Recent points were approximately hourly. This did not supply an older daily series or justify interpolating monthly values into daily observations. The URL, timestamp, point counts, and finding are retained in the coverage report; the probe responses remain ignored locally. We did not relabel concurrent players as daily unique users.

After the full pass, the shared archive contains 5,685 response records and projections and is 8,087,019 bytes. This includes a numeric outcome projection for each of the 1,000 historical requests, including unsuccessful outcomes. Original loose files and the earlier archive were preserved locally. Source bodies and local caches remain ignored. Offline replay retains the last online request/control summary instead of erasing it when the current run makes zero requests. Final verification passed 36 offline tests and all eleven code cells across the two notebooks. A freshly installed package rebuilt the original tables, classroom exports, all 1,000 historical outcomes, and the monthly comparisons from the shared archive and audit metadata alone. The resulting CSVs were byte-identical and no network requests or cache extraction were needed.

The sampling change solves the pilot's page-clustering problem, but our conclusions still depend on catalog coverage, Indie labeling, and measurement availability. The finished sample contains 1,014 distinct normalized developer labels and 967 publisher labels. These are name labels, not verified corporate identities.

[SteamSpy's limitations page](https://steamspy.com/about) warned during collection that some ownership estimates could repeat older values while recovery was underway, so that is important to keep in mind with our study. In our sample, 991 games report zero for the available recent-playtime measures, so playtime zeros need particularly careful interpretation. A zero current-player reading is also just one observation at one time; 886 games had such a reading during collection.

We also explored activity one, two, three, six, and twelve months after a player peak. The main sources provide current concurrency and SteamSpy's reported previous-day peak. The separate historical collection supplied monthly comparisons for a limited subset, but it did not establish exact all-time peak dates or individual-player retention. We did not calculate retention weights, and historical activity is no longer the main outcome.

The dataset is ready for exploratory analysis of the measurements we actually obtained. Tags can change over time, reviews come from a subset of players, ownership is estimated, and current concurrency varies with collection time - the analysis portion should describe associations and explain those limits.

*Artificial intelligence assisted with acquisition code, cleaning, and automated verification. Group members should review the implementation and be able to explain the methods and outputs before submission.*

## Current repository layout

We reorganized the files around the review-based question so teammates can distinguish the usable analysis dataset from the steps that produced it. During that reorganization, the content-screened CSV values did not change: there are still 741 games, 11,688 game-tag rows, and 393 distinct tags. The original 1,000-game tables and snapshot archive also remain byte-identical to the saved copies from before this reorganization.

| Earlier location | Current location |
|---|---|
| `data/analysis/` | `data/final/` for the two CSVs; screening audits moved to `data/supporting/` |
| `data/study/` | `data/supporting/` for original tables, frame/order, and collection audit |
| `data/snapshots.zip` | `data/source/snapshots.zip` |
| `data/history/` | `data/archive/player_history/` |
| `src/stat386_final_project/study.py` | `src/stat386_final_project/pipeline.py` |
| Historical/pilot/search code mixed with active modules | `archive/history.py`, `archive/pilot.py`, and `archive/search_frame.py` |
| Root acquisition account and project PDFs | This document and `docs/assignment/` |

The main package now has three substantive modules: source access, cleaning, and the pipeline that connects them. Public imports are explicit, and the command-line interface has two steps: `acquire` checks the saved collection without writing the final CSVs; `clean` reproduces the original tables and exports the classroom subset. Both default workflows are offline. The final dictionary is generated alongside the two CSVs and defines every exported column.

The notebooks use those same functions. They contain three acquisition cells and four cleaning cells, all executed with network access blocked. At that stage, the main test suite had 24 checks; another 12 checks for retired experiments are kept under `archive/tests/`. Both suites passed. A fresh installed wheel rebuilt the same original and final CSVs from only the archive and frozen metadata, without loose caches or imports of archived experiments. Original data hashes, final-export bytes, source-archive bytes, and local documentation links were checked. A verified local backup preserves the pre-reorganization files.

[cheatsheet.md](../cheatsheet.md) is the short guide for the team. The longer sections above preserve the acquisition history; they do not mean the historical-player experiment is still a required analysis step.


## Descriptive final exports

The final game table now retains the original Steam Store title, developer and publisher names, genres, and both the standardized and original release-date fields. We restored this context so teammates can identify and interpret the observations instead of looking up anonymous labels. A `steam_store_url` column is derived from each app ID; it does not require a new request or add a new observation.

The identification and context columns appear first in `data/final/games.csv`. Existing measurement, source-timestamp, and quality-flag columns remain available. Developer, publisher, and genre lists stay encoded as JSON arrays to avoid losing company names that contain commas.

The content rules are unchanged: 741 games remain included and 259 remain excluded, with the same 11,688 game-tag rows. Excluded records are not reintroduced. The screening audit still contains only IDs, decisions, and reason codes. The export summary records `names_anonymized: false`, and the final data dictionary describes the restored and derived fields.

A regression test checks that names, multi-company lists, release text, and genuine zero reviews survive export, while flagged games and unavailable metadata remain outside the final tables. The active suite now has 25 tests; the 12 archived-experiment tests remain separate.


Verification of the descriptive export passed 25 active tests, 12 archived-experiment tests, and all four cleaning-notebook cells with network access blocked. A freshly installed package reproduced the named exports from the snapshot archive and frozen metadata alone. All 741 included IDs, existing measurements, tag rows, and screening decisions were preserved; restored descriptive fields matched the original records exactly.
