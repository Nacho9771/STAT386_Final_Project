"""Public functions for acquiring, preparing, and analyzing the Steam project data."""

from .acquire import SteamClient
from .clean import clean_game, parse_owner_range, parse_release_date, prepare_safe_tables, validate_tables
from .pipeline import acquire_data, prepare_analysis_data, build_frame, collect_study, bundle_snapshots
from .features import load_final_data, wilson_lower_bound, add_review_features, tag_matrix, tag_summary, compare_tag, drop_price_outliers
from .viz import plot_review_distribution, plot_tag_comparison, plot_reviews_vs


def __getattr__(name):
    # Load collection helpers when requested, so the module's terminal command
    # can still run without importing the same module twice.
    if name in {"collect_games", "collect_more_data", "rebuild_collection2"}:
        from . import collect2
        return getattr(collect2, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    # Acquisition and cleaning
    "acquire_data", "prepare_analysis_data", "SteamClient",
    "clean_game", "parse_owner_range", "parse_release_date", "validate_tables",
    "prepare_safe_tables", "build_frame", "collect_study", "bundle_snapshots",
    "collect_games", "collect_more_data", "rebuild_collection2",
    # Analysis
    "load_final_data", "wilson_lower_bound", "add_review_features", "tag_matrix", "tag_summary", "compare_tag", "drop_price_outliers",
    # Figures
    "plot_review_distribution", "plot_tag_comparison", "plot_reviews_vs",
]
