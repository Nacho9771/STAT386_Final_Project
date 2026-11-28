"""Public functions for acquiring and preparing the Steam project data."""

from .acquire import SteamClient
from .clean import clean_game, parse_owner_range, parse_release_date, prepare_safe_tables, validate_tables
from .pipeline import acquire_data, prepare_analysis_data, build_frame, collect_study, bundle_snapshots

__all__ = [
    "acquire_data", "prepare_analysis_data", "SteamClient",
    "clean_game", "parse_owner_range", "parse_release_date", "validate_tables",
    "prepare_safe_tables", "build_frame", "collect_study", "bundle_snapshots",
]
