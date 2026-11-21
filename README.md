# Indie games, more like (W)Indie games
## A Data Analysis of Indie Games on Steam

Guiding Question: Can we determine what tags lead to a given indie game having a high amount of sales and high ratio of players to sales?

---
## API Information

API Documentation and Links:

Steam Web API
https://partner.steamgames.com/doc/webapi/IUserReviewsService

SteamSPY:
https://steamspy.com/api.php

---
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

- Among paid Indie Steam games and released from 2020–2025, which commonly occurring user tags are associated with greater review-based popularity, accounting for release age and current undiscounted price?

- How do available playtime or concurrent-player measures differ across those tag groups?

---
## Data Acquisition

For our data acquisition, we gathered and cleaned data from across these sources.

| Data Component | Importance | Contributing Information |
|---|---|---|
| Candidate catalog | Establish which games could enter the sample | Coverage, pagination, eligibility, sampling |
| Steam Store metadata | Release dates, prices, product types, developers, publishers | Currency, missing prices, free games, non-game products |
| SteamSpy game details | User tags; optional ownership and playtime estimates | Missing tags, estimate quality, field definitions |
| Steam review summaries | Consistent popularity and satisfaction measures | Languages, purchase type, off-topic filtering |

We gathered data from 2020 to 2025, and started with paid games (excluding DLC, demos, soundtracks, unreleased products, and free-to-play games for fair comparison). Indie games are defined via community tags, and if that doesn't provide sufficient data, then we will use the store genres.

We started with finiding the review count with fixed filters across every game, retaining positive and negative counts to calculate overall satisfaction. No reviews are also included to provide more context.

Asking OpenAI's Codex to review our data acquisition process, it recommended that we prioritize the following cleaning decisions:

- Preserve raw responses, collection timestamps, and request parameters; never manually edit the raw data.
- Join by appid, validate uniqueness, and count unmatched records.
- Parse dates with failure flags; calculate game age relative to the collection date.
- Store current base price and discounted price separately in a fixed currency. Current base price is not historical launch price.
- Keep unknown prices distinct from free games, and failed requests distinct from genuine zeros.
- Preserve owner-range lower and upper bounds. A midpoint would be an assumption, not an observed owner count.
- Create a game table and a separate game–tag table. After expanding tags, avoid accidentally counting each game multiple times in overall summaries.
- Report how many games were attempted, retrieved, excluded, and retained.

