"""Command-line interface for the NFL season prediction platform."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import platform_core as platform


def _print_json(value: object) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    config = platform.load_config()
    parser = argparse.ArgumentParser(description="NFL schedule, prediction, and recordkeeping tools")
    parser.add_argument("--db", default=str(platform.DATA_DIR / "picks.sqlite"), help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)

    refresh = commands.add_parser("refresh", help="refresh the nflverse schedule and results")
    refresh.add_argument("--url", default=config["schedule_url"])
    refresh.add_argument("--file", help="use a local nflverse CSV rather than downloading")

    template = commands.add_parser("template", help="create a weekly analyst-pick CSV")
    template.add_argument("--season", type=int, default=config["season"])
    template.add_argument("--week", type=int)
    template.add_argument("--output")

    import_command = commands.add_parser("import", help="validate and append one pick batch")
    import_command.add_argument("--file", required=True)

    forecast = commands.add_parser("forecast", help="save upcoming game probability forecasts")
    forecast.add_argument("--season", type=int, default=config["season"])
    forecast.add_argument("--week", type=int)

    commands.add_parser("backtest", help="run rolling-origin historical evaluation")
    commands.add_parser("evaluate", help="evaluate latest pregame saved forecasts")

    args = parser.parse_args(argv)
    database_path = Path(args.db)

    try:
        if args.command == "refresh":
            source = Path(args.file) if args.file else platform.DATA_DIR / "nflverse_games.csv"
            if args.file:
                schedule, warnings = platform.read_schedule(source)
                count = len(schedule)
            else:
                count, warnings = platform.download_schedule(args.url, source)
                schedule, read_warnings = platform.read_schedule(source)
                warnings.extend(read_warnings)
            with platform.initialize_database(database_path) as connection:
                platform.sync_games(connection, schedule)
            metadata = {
                "source_url": args.url if not args.file else config["schedule_url"],
                "loaded_from": str(source.resolve()) if args.file else None,
                "retrieved_at_utc": platform.iso_utc(platform.utc_now()),
                "usable_regular_season_games": count,
                "warnings": warnings,
            }
            (platform.DATA_DIR / "schedule_snapshot.json").write_text(
                json.dumps(metadata, indent=2), encoding="utf-8"
            )
            _print_json({"refreshed": count, "database": str(database_path), **metadata})
            return 0

        with platform.initialize_database(database_path) as connection:
            if args.command == "template":
                week = args.week or platform.earliest_upcoming_week(connection, args.season)
                if week is None:
                    raise ValueError(f"no upcoming games found for {args.season}")
                destination = Path(args.output) if args.output else platform.DATA_DIR / f"picks_{args.season}_week_{week:02d}.csv"
                count = platform.create_template(connection, args.season, week, destination)
                _print_json({"template": str(destination), "rows": count, "season": args.season, "week": week})
            elif args.command == "import":
                _print_json(platform.import_picks(connection, args.file))
            elif args.command == "forecast":
                week = args.week or platform.earliest_upcoming_week(connection, args.season)
                if week is None:
                    raise ValueError(f"no upcoming games found for {args.season}")
                result = platform.make_forecast(connection, args.season, week, config)
                _print_json(result)
            elif args.command == "backtest":
                report = platform.backtest(platform._db_games(connection), config)
                path = platform.write_json_report("backtest", report)
                _print_json({"report": str(path), "seasons": report})
            elif args.command == "evaluate":
                report = platform.evaluate(connection)
                path = platform.write_json_report("evaluation", report)
                report["report"] = str(path)
                _print_json(report)
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
