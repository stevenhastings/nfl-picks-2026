"""Command-line entry point for the NFL Lab."""

import argparse
import logging
from pathlib import Path

import duckdb
import yaml

from . import brief, health, jobs, operations, prediction_cli
from .collection_lock import pending_skips
from .collection import COLLECTORS, collect, rebuild_availability
from .collectors import odds
from .collectors.common import EASTERN, utc_now


def main(argv=None):
    parser = argparse.ArgumentParser(prog="nfl-lab")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="project directory containing config.yaml")
    subparsers = parser.add_subparsers(dest="command", required=True)
    command = subparsers.add_parser("collect", help="append a source collection")
    command.add_argument("name", choices=[*COLLECTORS, "all", "settlement", "odds"])
    start = command.add_mutually_exclusive_group()
    start.add_argument("--start-season", type=int)
    start.add_argument("--current-season", action="store_true")
    command.add_argument("--end-season", type=int)
    command.add_argument("--ingest-mode", choices=["backfill", "live"])
    subparsers.add_parser("rebuild-availability", help="apply availability rules to previously collected data")
    subparsers.add_parser("status", help="show collector health and storage usage")
    verify = subparsers.add_parser("verify", help="check coverage, provenance and storage integrity")
    verify.add_argument("--start-season", type=int)
    verify.add_argument("--end-season", type=int)
    verify.add_argument("--freeze-season", type=int)
    verify.add_argument("--freeze-week", type=int)
    experiment = subparsers.add_parser("experiment", help="run both 2018–2024 development experiments")
    experiment.add_argument("--panel", type=Path, help="replay from the bounded MLflow panel and sibling metadata")
    brief_parser = subparsers.add_parser("brief", help="write a point-in-time weekly game brief")
    brief_parser.add_argument("--week", type=int, required=True, choices=range(1, 23), metavar="N")
    brief_parser.add_argument("--season", type=int)
    subparsers.add_parser("health", help="check scheduled jobs and freshness over the last day")
    job = subparsers.add_parser("run-job", help="run and record a scheduled job")
    job.add_argument("job", choices=jobs.COMMANDS)
    prediction_cli.add_commands(subparsers)
    args = parser.parse_args(argv)

    project = args.root.resolve()
    if args.command == "run-job":
        return jobs.run(project, args.job, main)
    if args.command == "experiment":
        try:
            from .research.run import run as experiments
        except ImportError:
            parser.exit(1, "Install the optional research dependencies with pip install -e '.[research]'.\n")
        try:
            return experiments(project, args.panel)
        except (ValueError, OSError, duckdb.Error) as error:
            parser.exit(1, f"{error}\n")
    if args.command == "rebuild-availability":
        try:
            rebuild_availability(project / "data")
        except Exception as error:
            parser.exit(1, f"Could not rebuild availability: {error}\n")
        print("Availability and personnel changes refreshed.")
        return 0
    if args.command == "status":
        return _diagnose(parser, project, health.status)

    today = utc_now().astimezone(EASTERN).date()
    current = today.year - (today.month < 9)
    if args.command == "brief":
        return _diagnose(parser, project, brief.write, args.season or current, args.week)
    if args.command in prediction_cli.COMMANDS:
        try:
            return prediction_cli.run(args, project, current)
        except (ValueError, OSError, duckdb.Error) as error:
            parser.exit(1, f"{error}\n")

    config = yaml.safe_load((project / "config.yaml").read_text(encoding="utf-8"))
    if args.command == "health":
        return _diagnose(parser, project, operations.report, config.get("odds", {}))
    end_season = args.end_season if args.end_season is not None else current
    start_season = args.start_season if args.start_season is not None else config["start_season"]
    if args.command == "collect" and args.current_season:
        start_season = current
    if not 1999 <= start_season <= end_season:
        parser.error("expected 1999 <= start season <= end season")

    if args.command == "verify":
        if (args.freeze_season is None) != (args.freeze_week is None):
            parser.error("--freeze-season and --freeze-week must be provided together")

        def run_checks(db, data_dir):
            passed = health.verify(db, data_dir, start_season, end_season)
            if args.freeze_season is not None:
                passed = health.verify_freeze(db, args.freeze_season, args.freeze_week) and passed
            return passed

        return _diagnose(parser, project, run_checks)

    log_dir = project / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[
        logging.StreamHandler(), logging.FileHandler(log_dir / "collection.log", encoding="utf-8"),
    ])
    if args.name == "odds":
        try:
            return 0 if odds.collect(project, config.get("odds", {})) else 1
        except (OSError, ValueError, duckdb.Error) as error:
            logging.error("Odds collection stopped (%s).", type(error).__name__)
            return 1
    names = {"all": list(COLLECTORS), "settlement": ["schedules", "results"]}.get(args.name, [args.name])
    ingest_mode = args.ingest_mode or ("live" if args.current_season else "backfill")
    try:
        success = collect(
            names, project / "data", start_season=start_season, end_season=end_season,
            ingest_mode=ingest_mode, backoff=config["retry_backoff_seconds"],
            weather_forecasts=config["weather_forecasts"] and ingest_mode == "live",
        )
    except Exception as error:
        logging.error("Collection could not run: %s", error)
        return 1
    return 0 if success else 1


def _diagnose(parser, project, command, *args):
    data_dir = project / "data"
    database = data_dir / "lab.duckdb"
    if not database.is_file():
        parser.error("no lab database found; run nfl-lab collect first")
    try:
        with duckdb.connect(str(database), read_only=True) as connection:
            connection.execute("SET TimeZone='UTC'")
            return int(command(connection, data_dir, *args) is False)
    except (duckdb.Error, ValueError, OSError) as error:
        for _, entry in pending_skips(data_dir):
            print(f"WARN {entry['ended_at']} {entry['collector']}: {entry['error']}")
        parser.exit(1, f"Could not read lab database: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
