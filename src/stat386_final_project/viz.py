"""Plotting helpers so figures in the report and the app look the same.

Each function takes a DataFrame produced by ``features`` and returns a
matplotlib Figure. Returning the figure (rather than calling ``plt.show()``)
lets the caller decide what to do with it: show it in a notebook, save it
for the report, or pass it to ``st.pyplot`` in the Streamlit app.
"""

from __future__ import annotations

import matplotlib.pyplot as plt
from matplotlib.ticker import NullLocator
import numpy as np
import pandas as pd

ACCENT = "#2a6f97"
MUTED = "#9aa5b1"
NEGATIVE = "#c8553d"


def _clean_axes(ax) -> None:
    """Remove the top and right borders, which carry no information."""
    ax.spines[["top", "right"]].set_visible(False)


def plot_review_distribution(games: pd.DataFrame) -> plt.Figure:
    """Histogram of review counts on a log scale.

    Parameters
    ----------
    games : DataFrame
        Game table with a ``review_total`` column.

    Returns
    -------
    Figure
        Bars are binned on log(1 + reviews) so games with 0, 10, 100, and
        1,000 reviews are equally spaced. Tick labels show actual counts.
        A dashed line marks the median.

    Notes
    -----
    On a regular scale, a few games with thousands of reviews squeeze
    everything else into one bar next to zero.
    """
    values = np.log1p(games["review_total"].dropna())
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.hist(values, bins=30, color=ACCENT, edgecolor="white")

    ticks = [0, 1, 10, 100, 1000, 10000]
    ticks = [t for t in ticks if np.log1p(t) <= values.max() + 0.5]
    ax.set_xticks(np.log1p(ticks), [f"{t:,}" for t in ticks])

    median = games["review_total"].median()
    ax.axvline(np.log1p(median), color="black", linestyle="--", linewidth=1)
    ax.annotate(f"median = {median:g} reviews", xy=(np.log1p(median), ax.get_ylim()[1] * 0.92),
                xytext=(6, 0), textcoords="offset points")

    ax.set_xlabel("Number of reviews (log scale)")
    ax.set_ylabel("Number of games")
    ax.set_title(f"Most indie games get very few reviews (n = {len(values):,} games)", loc="left")
    _clean_axes(ax)
    fig.tight_layout()
    return fig


def plot_tag_comparison(summary: pd.DataFrame, top_n: int = 10) -> plt.Figure:
    """Dot plot of the tags most and least associated with reviews.

    Parameters
    ----------
    summary : DataFrame
        Output of ``features.tag_summary``.
    top_n : int, default 10
        How many tags to show from each end of the ranking.

    Returns
    -------
    Figure
        One row per tag. The dot shows how many reviews games with the tag
        typically get compared with games without it (1x = the same). The
        axis is logarithmic, so 2x and 0.5x sit the same distance from 1x.
        Labels give the tag and its number of games; the ratio is printed
        next to each dot.

    Notes
    -----
    The ratios are unadjusted (see ``tag_summary``). Tags with a high share
    of Store-sourced tags are drawn hollow as a reminder that part of their
    result may reflect the data source rather than the tag.
    """
    ranked = summary.sort_values("review_ratio")
    shown = pd.concat([ranked.head(top_n), ranked.tail(top_n)]).drop_duplicates("tag")
    overall_store = 0.29
    flagged = (shown["pct_store_tags"] > overall_store + 0.10).to_numpy()
    ratio = shown["review_ratio"].to_numpy()
    above = ratio >= 1

    fig, ax = plt.subplots(figsize=(9, 0.34 * len(shown) + 2.2))
    y = np.arange(len(shown))
    colors = np.where(above, ACCENT, NEGATIVE)
    ax.hlines(y, 1, ratio, color=MUTED, linewidth=1)
    ax.scatter(ratio[~flagged], y[~flagged], color=colors[~flagged], s=50, zorder=3)
    ax.scatter(ratio[flagged], y[flagged], facecolors="white", edgecolors=colors[flagged],
               linewidths=1.5, s=50, zorder=3)
    ax.axvline(1, color="black", linewidth=0.8)

    # Print each ratio beside its dot, on the outside of the line.
    for yi, r, up in zip(y, ratio, above):
        ax.annotate(f"{r:.1f}×", (r, yi), xytext=(8 if up else -8, 0), textcoords="offset points",
                    ha="left" if up else "right", va="center", fontsize=9, color="#333333")

    ax.set_xscale("log")
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xticks([0.25, 0.5, 1, 2, 4, 8], ["¼×", "½×", "1×\n(same)", "2×", "4×", "8×"])
    ax.set_xlim(0.18, 12)
    ax.set_yticks(y, [f"{t} ({n} games)" for t, n in zip(shown["tag"], shown["n_games"])])

    # Direction labels above the plot so readers know which side is which.
    # x is in data units (just either side of 1x); y is in axes units (just above the top).
    ax.text(1.06, 1.01, "More reviews →", transform=ax.get_xaxis_transform(),
            ha="left", va="bottom", color=ACCENT, fontsize=10, fontweight="bold")
    ax.text(0.94, 1.01, "← Fewer reviews", transform=ax.get_xaxis_transform(),
            ha="right", va="bottom", color=NEGATIVE, fontsize=10, fontweight="bold")

    ax.set_xlabel("Typical reviews for games with the tag, compared with games without it")
    fig.suptitle("Games with these tags typically get more, or fewer, reviews than games without them",
                 x=0.02, ha="left", fontsize=12)
    note = (f"Top and bottom {top_n} of {len(summary)} tags. Unadjusted for price, age, or tag source. "
            "Hollow dot = many of these games' tags came from the Steam Store fallback, "
            "which is linked to fewer reviews.")
    fig.text(0.02, 0.01, note, fontsize=8, color="#555555", wrap=True)
    _clean_axes(ax)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    return fig


def plot_reviews_vs(games: pd.DataFrame, column: str) -> plt.Figure:
    """Scatterplot of log reviews against another numeric column.

    Parameters
    ----------
    games : DataFrame
        Game table after ``features.add_review_features``.
    column : str
        A numeric column, e.g. ``"base_price_usd"`` or ``"days_since_release"``.

    Returns
    -------
    Figure
        One semi-transparent dot per game (overlapping dots appear darker),
        with a line through the median log reviews in bins of ``column`` to
        show the trend without assuming it is a straight line.
    """
    if "log_reviews" not in games.columns:
        raise ValueError("Run features.add_review_features(games) first.")
    if column not in games.columns:
        raise ValueError(f"Column {column!r} is not in the games table.")

    data = games[[column, "log_reviews"]].dropna()
    # Hide extreme x values (beyond the 99th percentile) so a few outliers,
    # e.g. a $200 game, don't squeeze everyone else into one corner.
    cutoff = data[column].quantile(0.99)
    hidden = int((data[column] > cutoff).sum())
    data = data[data[column] <= cutoff]

    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.scatter(data[column], data["log_reviews"], s=14, alpha=0.35, color=ACCENT, linewidth=0)

    bins = pd.qcut(data[column], q=8, duplicates="drop")
    trend = data.groupby(bins, observed=True).agg(x=(column, "median"), y=("log_reviews", "median"))
    ax.plot(trend["x"], trend["y"], color="black", marker="o", linewidth=1.5, label="Median by bin")

    ticks = [t for t in [0, 1, 10, 100, 1000, 10000] if np.log1p(t) <= data["log_reviews"].max() + 0.5]
    ax.set_yticks(np.log1p(ticks), [f"{t:,}" for t in ticks])
    labels = {"base_price_usd": "Undiscounted price (USD)",
              "days_since_release": "Days since release"}
    label = labels.get(column, column)
    ax.set_xlabel(label)
    ax.set_ylabel("Reviews (log scale)")
    note = f"; {hidden} extreme value{'s' if hidden != 1 else ''} not shown" if hidden else ""
    ax.set_title(f"Reviews vs. {label} (n = {len(data):,}{note})", loc="left")
    ax.legend(frameon=False)
    _clean_axes(ax)
    fig.tight_layout()
    return fig
