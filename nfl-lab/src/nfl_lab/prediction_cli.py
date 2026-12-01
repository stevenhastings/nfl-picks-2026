"""Command handlers for prediction, grading, and evaluation."""

from datetime import datetime
from pathlib import Path

import duckdb
from .collection_lock import flush_skips, writer_lock

from . import backtest, export, grading, hypotheses, predict
from .collection import _transaction
from .storage.store import initialize


def add_commands(commands):
    freeze = commands.add_parser("predict", help="freeze baseline predictions for known games")
    freeze.add_argument("--season", type=int)
    freeze.add_argument("--week", type=int)
    freeze.add_argument("--due", action="store_true", help="only games within two hours of kickoff")

    grade = commands.add_parser("grade", help="grade settled predictions and refresh weekly reports")
    grade.add_argument("--season", type=int)
    grade.add_argument("--week", type=int)

    quote = commands.add_parser("market-quote", help="record a sourced pregame quote")
    quote.add_argument("game_id")
    quote.add_argument("--quoted-at", required=True, type=datetime.fromisoformat)
    quote.add_argument("--source", required=True)
    quote.add_argument("--spread", type=float, help="expected home margin, positive when home is favored")
    quote.add_argument("--total", type=float)
    quote.add_argument("--home-moneyline", type=int)
    quote.add_argument("--away-moneyline", type=int)

    replay = commands.add_parser("backtest", help="run a walk-forward Elo versus closing market benchmark")
    replay.add_argument("--start-season", type=int, default=2018)
    replay.add_argument("--end-season", type=int, default=2025)

    log = commands.add_parser("export", help="write predictions_log.csv using the skill template")
    log.add_argument("--template", type=Path)
    log.add_argument("--output", type=Path)

    seeds = commands.add_parser("seed-hypotheses", help="import the skill ledger's TESTING entries")
    seeds.add_argument("--ledger", type=Path)


COMMANDS = {"predict", "grade", "market-quote", "backtest", "export", "seed-hypotheses"}


def run(args, project, current_season):
    data = project / "data"
    database = data / "lab.duckdb"
    if not database.is_file():
        raise ValueError("No lab database found. Collect data first.")
    if args.command == "backtest":
        if args.start_season > args.end_season:
            raise ValueError("Start season must be before or equal to end season.")
        with duckdb.connect(str(database), read_only=True) as db:
            db.execute("SET TimeZone='UTC'")
            rows, coverage = backtest.run(db, args.start_season, args.end_season)
        if not rows:
            raise ValueError("No matched Elo and market benchmark games in this range.")
        file = project / "reports" / f"backtest_{args.start_season}_{args.end_season}.md"
        file.parent.mkdir(exist_ok=True)
        file.write_text(backtest.render(rows, coverage, args.start_season, args.end_season), encoding="utf-8")
        print(file)
        return 0
    if args.command == "export":
        with duckdb.connect(str(database), read_only=True) as db:
            db.execute("SET TimeZone='UTC'")
            print(export.write_log(db, project, template=args.template, output=args.output))
        return 0

    with writer_lock(data, [args.command]):
        with duckdb.connect(str(database)) as db:
            initialize(db)
            flush_skips(db, data)
            with _transaction(db):
                if args.command == "predict":
                    if args.week is None and not args.due:
                        raise ValueError("Specify --week for a manual run or use --due.")
                    season = args.season or (None if args.due and args.week is None else current_season)
                    result = predict.freeze(db, season=season, week=args.week, due=args.due)
                    print(f"{result['games']} games selected, {result['official']} official predictions, "
                          f"{result['late']} late, {result['without_market']} without usable pregame quotes.")
                elif args.command == "market-quote":
                    print(predict.add_quote(db, game_id=args.game_id, quoted_at=args.quoted_at, source=args.source,
                                            spread=args.spread, total=args.total, home_moneyline=args.home_moneyline,
                                            away_moneyline=args.away_moneyline))
                elif args.command == "seed-hypotheses":
                    ledger = args.ledger or (project / "skill" / "templates" / "knowledge_ledger.md")
                    entries = hypotheses.seed(db, ledger)
                    print(f"Seeded {len(entries)} TESTING hypotheses: {', '.join(entries)}.")
                else:
                    print(f"{grading.grade(db)} new grades.")
            if args.command in {"predict", "grade"}:
                for path in grading.write_weekly_reports(db, project, season=args.season, week=args.week):
                    print(path)
    return 0
