"""Public functions for acquiring, preparing, and analyzing the Steam project data."""

from .acquire import SteamClient
from .clean import clean_game, parse_owner_range, parse_release_date, prepare_safe_tables, validate_tables
from .pipeline import acquire_data, prepare_analysis_data, build_frame, collect_study, bundle_snapshots
from .features import load_final_data, wilson_lower_bound, add_review_features, tag_matrix, tag_summary, compare_tag
from .viz import plot_review_distribution, plot_tag_comparison, plot_reviews_vs

__all__ = [
    # Acquisition and cleaning
    "acquire_data", "prepare_analysis_data", "SteamClient",
    "clean_game", "parse_owner_range", "parse_release_date", "validate_tables",
    "prepare_safe_tables", "build_frame", "collect_study", "bundle_snapshots",
    # Analysis
    "load_final_data", "wilson_lower_bound", "add_review_features", "tag_matrix", "tag_summary", "compare_tag",
    # Figures
    "plot_review_distribution", "plot_tag_comparison", "plot_reviews_vs",
]
