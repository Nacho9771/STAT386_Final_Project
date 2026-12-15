"""Streamlit app for exploring how Steam community tags relate to indie game popularity.

Run locally from the project root with:
    uv run streamlit run streamlit_app.py

All data processing and figures come from the stat386_final_project package,
so the app shows the same results as the report.
"""

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from stat386_final_project import (add_review_features, compare_tag, drop_price_outliers, load_final_data,
                                   plot_review_distribution, plot_reviews_vs, plot_tag_comparison,
                                   tag_summary)

DATA_DIR = Path(__file__).parent / "data"
DATA_VERSION = 2   # Collection 2: 10,000 eligible games before content screening
MAX_PRICE = 100.0  # games above this are excluded as listing anomalies (see drop_price_outliers)
SOURCE_LABELS = {"steamspy": "SteamSpy", "steam_store": "Steam Store fallback"}

st.set_page_config(page_title="Indie Game Tags on Steam", layout="wide")


@st.cache_data
def load_data() -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Load the analysis tables once and reuse them across interactions."""
    games, tags = load_final_data(DATA_DIR, version=DATA_VERSION)
    total = len(games)
    games, tags = drop_price_outliers(games, tags, max_price=MAX_PRICE)
    games = add_review_features(games)
    games["release_year"] = games["release_date"].dt.year.astype("Int64")
    # Price bands for within-group comparisons; edges follow common Steam price points.
    games["price_band"] = pd.cut(games["base_price_usd"], [0, 2.99, 4.99, 9.99, 19.99, MAX_PRICE],
                                 labels=["Under $3", "$3–5", "$5–10", "$10–20", "$20+"])
    games["tag_source_label"] = games["tag_source"].map(SOURCE_LABELS)
    return games, tags, total - len(games)


def show(fig) -> None:
    """Draw a matplotlib figure, then close it so figures don't pile up in memory."""
    st.pyplot(fig)
    plt.close(fig)


games, tags, n_price_outliers = load_data()

# ---------------------------------------------------------------- Sidebar filters
st.sidebar.header("Filter the games")
st.sidebar.caption("Filters apply to every tab.")

price_max = float(games["base_price_usd"].max())
price_range = st.sidebar.slider("Undiscounted price (USD)", 0.0, price_max, (0.0, price_max), step=1.0)

years = sorted(games["release_year"].dropna().unique().tolist())
year_range = st.sidebar.select_slider("Release year", options=years, value=(years[0], years[-1]))

source_choice = st.sidebar.radio(
    "Tag source",
    ["All games", "SteamSpy tags only"],
    help=("Tags came from SteamSpy, or from the Steam Store page when SteamSpy had none. "
          "Store-fallback games are mostly recent releases with fewer reviews. Choosing "
          "'SteamSpy tags only' checks whether a result holds without them."),
)

min_games = st.sidebar.slider("Minimum games per tag", 10, 200, 50, step=10,
                              help="Tags on fewer games are hidden, since comparisons based "
                                   "on a handful of games are mostly noise.")

mask = (games["base_price_usd"].between(*price_range)
        & games["release_year"].between(*year_range))
if source_choice == "SteamSpy tags only":
    mask &= games["tag_source"] == "steamspy"
filtered = games[mask]
filtered_tags = tags[tags["appid"].isin(filtered["appid"])]

st.sidebar.metric("Games selected", f"{len(filtered):,} of {len(games):,}")

# ---------------------------------------------------------------- Header
st.title("Which tags go with popular indie games on Steam?")
st.markdown(
    "Among **paid indie games released on Steam from 2020 to 2025**, how are community tags "
    "associated with popularity? We measure popularity by **number of reviews**, since "
    "Steam does not publish sales. Results show associations, not causes."
)

if len(filtered) < 20:
    st.warning(f"Only {len(filtered)} games match these filters. That is too few for meaningful "
               "comparisons. Widen the price or year range in the sidebar.")
    st.stop()

overview, explorer, single, browse = st.tabs(
    ["Overview", "Tag explorer", "Compare one tag", "Browse games"])

# ---------------------------------------------------------------- Overview
with overview:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Games", f"{len(filtered):,}")
    c2.metric("Median reviews", f"{filtered['review_total'].median():g}")
    c3.metric("With 10+ reviews", f"{filtered['has_10_reviews'].mean():.0%}")
    c4.metric("With no reviews", f"{(filtered['review_total'] == 0).mean():.0%}")

    st.subheader("Most indie games get very few reviews")
    st.markdown("Review counts are shown on a log scale: a few games have thousands of reviews, "
                "while the typical game has only a handful.")
    show(plot_review_distribution(filtered))

    st.subheader("Price and release age")
    st.markdown("Our question asks about tags *after accounting for* price and release age, "
                "so it helps to see how each relates to reviews on its own. The black line "
                "follows the median within bins.")
    choice = st.radio("Compare reviews against", ["Price", "Days since release"], horizontal=True)
    column = "base_price_usd" if choice == "Price" else "days_since_release"
    show(plot_reviews_vs(filtered, column))

# ---------------------------------------------------------------- Tag explorer
with explorer:
    st.markdown(
        "Each tag compares **games with the tag** to **games without it** within your current "
        "filters. A ratio of 2× means tagged games typically get about twice the reviews. "
        "These are unadjusted comparisons; use **Compare one tag** to check a tag within "
        "release years."
    )
    summary = tag_summary(filtered, filtered_tags, min_games=min_games)
    summary = summary.dropna(subset=["review_ratio"])

    if summary.empty:
        st.info(f"No tag appears on at least {min_games} of the selected games. "
                "Lower the minimum in the sidebar or widen the filters.")
    else:
        top_n = st.slider("Tags to show from each end", 3, 15, 10)
        show(plot_tag_comparison(summary, top_n=top_n))

        st.subheader("All tags")
        table = summary[["tag", "n_games", "median_reviews", "review_ratio", "pct_10_reviews",
                         "median_wilson", "median_price", "pct_store_tags", "top_game"]]
        st.dataframe(
            table, hide_index=True, width="stretch",
            column_config={
                "tag": "Tag",
                "n_games": "Games",
                "median_reviews": st.column_config.NumberColumn("Median reviews", format="%.1f"),
                "review_ratio": st.column_config.NumberColumn("Review ratio", format="%.2f×"),
                "pct_10_reviews": st.column_config.NumberColumn("10+ reviews", format="percent"),
                "median_wilson": st.column_config.NumberColumn("Median Wilson score", format="%.2f"),
                "median_price": st.column_config.NumberColumn("Median price", format="$%.2f"),
                "pct_store_tags": st.column_config.NumberColumn("Store-sourced tags", format="percent"),
                "top_game": "Most-reviewed game",
            },
        )
        st.caption("Wilson score: review quality adjusted for sample size (0 to 1), so a game with "
                   "1 positive review out of 1 does not outrank one with 900 out of 1,000.")

# ---------------------------------------------------------------- Compare one tag
with single:
    counts = filtered_tags.groupby("tag")["appid"].nunique().sort_values(ascending=False)
    options = counts[counts >= 10].index.tolist()
    if not options:
        st.info("No tag appears on at least 10 of the selected games. Widen the filters.")
    else:
        default = options.index("Rogue-lite") if "Rogue-lite" in options else 0
        tag = st.selectbox("Choose a tag", options, index=default,
                           format_func=lambda t: f"{t} ({counts[t]} games)")

        overall = compare_tag(filtered, filtered_tags, tag)
        with_row = overall[overall["has_tag"]]
        without_row = overall[~overall["has_tag"]]
        if with_row.empty or without_row.empty:
            st.info(f"Every selected game is on one side of this comparison for {tag}, so there is "
                    "nothing to compare. Try widening the filters.")
        else:
            w, wo = with_row.iloc[0], without_row.iloc[0]
            c1, c2, c3 = st.columns(3)
            c1.metric("Median reviews", f"{w['median_reviews']:g}",
                      f"{w['median_reviews'] - wo['median_reviews']:+g} vs. without")
            c2.metric("With 10+ reviews", f"{w['pct_10_reviews']:.0%}",
                      f"{(w['pct_10_reviews'] - wo['pct_10_reviews']) * 100:+.0f} pts vs. without")
            c3.metric("Median Wilson score", f"{w['median_wilson']:.2f}",
                      f"{w['median_wilson'] - wo['median_wilson']:+.2f} vs. without")

            st.subheader("Does it hold within groups?")
            split = st.radio("Compare within", ["Release year", "Price range", "Tag source"],
                             horizontal=True)
            column, explanation = {
                "Release year": ("release_year",
                                 "Older games have had more time to collect reviews, so a tag common "
                                 "among older games could look popular for that reason alone."),
                "Price range": ("price_band",
                                "Pricier games tend to get more reviews, so a tag common among "
                                "pricier games could look popular for that reason alone."),
                "Tag source": ("tag_source_label",
                               "Games whose tags came from the Steam Store fallback are mostly recent "
                               "and have fewer reviews, so tag source could create a false difference."),
            }[split]
            st.markdown(f"{explanation} Comparing **within each group** removes that difference. "
                        "If the tag's bar is higher in most groups, this variable does not explain "
                        "the pattern.")

            by_group = compare_tag(filtered, filtered_tags, tag, by=column)
            wide = by_group.pivot(index=column, columns="has_tag", values="pct_10_reviews")
            wide = wide.rename(columns={True: f"With {tag}", False: f"Without {tag}"})
            wide = wide.reindex(columns=[f"Without {tag}", f"With {tag}"])

            fig, ax = plt.subplots(figsize=(8, 4))
            positions = range(len(wide))
            ax.bar([p - 0.2 for p in positions], wide.iloc[:, 0] * 100, width=0.4,
                   color="#9aa5b1", label=wide.columns[0])
            ax.bar([p + 0.2 for p in positions], wide.iloc[:, 1] * 100, width=0.4,
                   color="#2a6f97", label=wide.columns[1])
            ax.set_xticks(list(positions), [str(i) for i in wide.index])
            ax.set_ylabel("Games with 10+ reviews (%)")
            ax.set_xlabel(split)
            ax.set_ylim(0, 100)
            ax.spines[["top", "right"]].set_visible(False)
            ax.legend(frameon=False)
            fig.tight_layout()
            show(fig)

            if (by_group["n_games"] < 10).any():
                st.caption("Some groups have fewer than 10 games, so those bars are unstable. "
                           "See the counts below.")
            with st.expander("Counts behind this chart"):
                st.dataframe(by_group, hide_index=True, width="stretch")

# ---------------------------------------------------------------- Browse games
with browse:
    all_tags = sorted(filtered_tags["tag"].unique())
    chosen = st.multiselect("Show games with all of these tags", all_tags,
                            placeholder="Leave empty to show every selected game")
    view = filtered
    if chosen:
        has_all = (filtered_tags[filtered_tags["tag"].isin(chosen)]
                   .groupby("appid")["tag"].nunique() == len(chosen))
        view = filtered[filtered["appid"].isin(has_all[has_all].index)]

    if view.empty:
        st.info("No selected games have all of those tags. Remove a tag or widen the filters.")
    else:
        st.caption(f"{len(view):,} games, most reviewed first.")
        export = view.drop(columns=["price_band", "tag_source_label"]).copy()
        for list_column in ["developers", "publishers", "genres", "quality_flags"]:
            export[list_column] = export[list_column].apply("; ".join)
        st.download_button("Download these games (CSV)", export.to_csv(index=False),
                           file_name="indie_games_selection.csv", mime="text/csv",
                           help="Every column for the games currently shown, after all filters.")
        columns = ["name", "release_date", "base_price_usd", "review_total", "wilson_score",
                   "tag_source", "steam_store_url"]
        st.dataframe(
            view.sort_values("review_total", ascending=False)[columns]
                .assign(tag_source=lambda d: d["tag_source"].map(SOURCE_LABELS)),
            hide_index=True, width="stretch",
            column_config={
                "name": "Game",
                "release_date": st.column_config.DateColumn("Released"),
                "base_price_usd": st.column_config.NumberColumn("Price", format="$%.2f"),
                "review_total": "Reviews",
                "wilson_score": st.column_config.NumberColumn("Wilson score", format="%.2f"),
                "tag_source": "Tag source",
                "steam_store_url": st.column_config.LinkColumn("Steam page", display_text="Open"),
            },
        )

st.divider()
st.caption(f"Data collected December 13–14, 2026 from the Steam Store, Steam reviews API, and SteamSpy: "
           f"{len(games):,} content-screened games. {n_price_outliers} games priced above "
           f"${MAX_PRICE:.0f} are excluded as listing anomalies. Review counts are not sales.")
