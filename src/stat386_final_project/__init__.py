"""Tools for the STAT386 indie-game project."""

from importlib import import_module

from .clean import clean_game, parse_owner_range, parse_release_date, validate_tables

__all__ = ["SteamClient", "run_pilot", "build_frame", "collect_study", "bundle_snapshots",
           "clean_game", "parse_owner_range", "parse_release_date", "validate_tables"]


def __getattr__(name):
    """Expose collection tools without preloading modules used by ``python -m``."""
    modules = {"SteamClient": "acquire", "run_pilot": "acquire",
               "build_frame": "study", "collect_study": "study", "bundle_snapshots": "study"}
    if name not in modules:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{modules[name]}", __name__), name)
    globals()[name] = value
    return value


def main() -> None:
    """Run the acquisition command without importing it during package startup."""
    from .acquire import main as acquire_main

    acquire_main()
