"""Two commands for the main workflow: acquire and clean."""

import argparse
import json

from . import acquire_data, prepare_analysis_data
from .acquire import AcquisitionError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["acquire", "clean"])
    parser.add_argument("--data-dir", default="data", help="Folder containing source and supporting inputs")
    parser.add_argument("--online", action="store_true", help="Allow requests during acquisition; default is offline")
    args = parser.parse_args()
    if args.step == "clean" and args.online:
        parser.error("Cleaning uses saved responses only; --online applies to acquire.")
    try:
        if args.step == "acquire":
            report = acquire_data(args.data_dir, offline=not args.online)
            summary = {key: report[key] for key in ("attempted", "retained", "network_requests")}
        else:
            report = prepare_analysis_data(args.data_dir)
            summary = {key: report[key] for key in ("input_games", "included_games", "tag_rows", "network_requests")}
        print(json.dumps(summary, indent=2))
    except AcquisitionError as error:
        parser.exit(1, f"Could not finish {args.step}: {error}\n")


if __name__ == "__main__":
    main()
