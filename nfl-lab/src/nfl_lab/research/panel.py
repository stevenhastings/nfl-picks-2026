"""Build the bounded, point-in-time research input panel."""

from collections import defaultdict
from datetime import timedelta

import pandas as pd

from ..baselines import Elo, franchise, market_probability
from ..predict import records

WARMUP_START = 2015
FIRST_SEASON = 2018
LAST_SEASON = 2024
HOLDOUT = 2025
AVAILABILITY = "greatest(as_of,published_at,CASE WHEN ingest_mode='live' THEN collected_at END)"


def _bounded_rows(db, table, columns, where="", latest=""):
    return records(db.sql(f"""
        SELECT {columns} FROM {table}
        WHERE season BETWEEN {WARMUP_START} AND {LAST_SEASON} {where}
        {latest}
    """))


def _latest(keys):
    return f"""QUALIFY row_number() OVER (
        PARTITION BY {keys} ORDER BY collected_at DESC,run_id DESC
    )=1"""


def _game_rows(db, data_dir):
    schedules = _bounded_rows(
        db, "schedules", f"*, {AVAILABILITY} AS schedule_at",
        "AND kickoff IS NOT NULL AND as_of IS NOT NULL", _latest("game_id"),
    )
    finals = {row["game_id"]: row for row in _bounded_rows(
        db, "results", f"game_id,home_score,away_score,{AVAILABILITY} AS label_at,collected_at",
        "AND as_of IS NOT NULL", _latest("game_id"),
    )}
    closing = {row["game_id"]: row for row in records(db.sql(f"""
        SELECT game_id,closing_spread AS spread,closing_home_moneyline AS home_moneyline,
            closing_away_moneyline AS away_moneyline,as_of AS market_at,collected_at
        FROM closing_lines
        WHERE try_cast(left(game_id,4) AS INTEGER) BETWEEN {WARMUP_START} AND {LAST_SEASON}
        {_latest("game_id")}
    """))}
    sources = sorted({row[0] for row in db.sql("""
        SELECT snapshot_dir FROM collection_runs
        WHERE collector='schedules' AND status IN ('succeeded','partial') AND snapshot_dir IS NOT NULL
    """).fetchall()})
    starters = {}
    # The source files can span seasons. The SQL filter excludes 2025 before dereferencing QB fields.
    for directory in sources:
        for snapshot in sorted((data_dir / directory).glob("*.parquet")):
            rows = records(db.execute(f"""
                SELECT payload->>'game_id' AS game_id,run_id,nullif(payload->>'home_qb_id','') AS home_qb,
                    nullif(payload->>'away_qb_id','') AS away_qb
                FROM read_parquet(?)
                WHERE try_cast(payload->>'season' AS INTEGER) BETWEEN {WARMUP_START} AND {LAST_SEASON}
            """, [str(snapshot)]))
            starters.update({(row["game_id"], row["run_id"]): row for row in rows})
    week_start = {}
    games = []
    snapshot_times = []
    for row in schedules:
        key = (row["season"], row["week"])
        week_start[key] = min(week_start.get(key, row["kickoff"]), row["kickoff"])
        final = finals.get(row["game_id"])
        if final is None:
            continue
        quote = closing.get(row["game_id"], {})
        # The closing benchmark is an at-kickoff measurement, a distinct clock from feature freeze.
        close_probability = market_probability(quote) if quote.get("market_at") == row["kickoff"] else None
        starter = starters.get((row["game_id"], row["run_id"]), {})
        snapshot_times.extend(x["collected_at"] for x in (row, final, quote) if "collected_at" in x)
        games.append({
            **row, **final, "market_probability": close_probability,
            "market_at": quote.get("market_at"), "home_qb": starter.get("home_qb"),
            "away_qb": starter.get("away_qb"),
        })
    for game in games:
        game["fold_cutoff"] = week_start[(game["season"], game["week"])] - timedelta(hours=2)
        game["cutoff"] = game["kickoff"] - timedelta(hours=2)
        game["target"] = (
            int(game["home_score"] > game["away_score"]) if game["home_score"] != game["away_score"] else None
        )
    return games, snapshot_times


def _epa(db):
    rows = db.sql(f"""
        WITH plays AS (
            SELECT * FROM play_by_play
            WHERE season BETWEEN {WARMUP_START} AND {LAST_SEASON} AND as_of IS NOT NULL
            {_latest("game_id,play_id")}
        ), relevant AS (
            SELECT * FROM plays
            WHERE play_type IN ('pass','run') AND epa IS NOT NULL AND isfinite(epa)
              AND posteam IS NOT NULL AND defteam IS NOT NULL
        )
        SELECT game_id,posteam AS team,'off' AS side,count(*) n,sum(epa) epa,
            max({AVAILABILITY}) available,max(collected_at) captured
        FROM relevant GROUP BY game_id,posteam
        UNION ALL
        SELECT game_id,defteam,'def',count(*),sum(epa),max({AVAILABILITY}),max(collected_at)
        FROM relevant GROUP BY game_id,defteam
    """).fetchall()
    return {(game, franchise(team), side): (n, epa, available) for game, team, side, n, epa, available, _ in rows}, [
        row[-1] for row in rows
    ]


UNITS = {
    **dict.fromkeys("QB RB FB WR TE T G C OL OT OG".split(), "offense"),
    **dict.fromkeys("DE DT DL NT LB ILB OLB CB S FS SS DB".split(), "defense"),
    **dict.fromkeys("K P LS".split(), "special"),
}
UNIT_NAMES = ("offense", "defense", "special")


def _visible_injuries(rows, cutoff, include_estimated):
    latest = {}
    for row in rows:
        if (row["available"] >= cutoff or not (row["player_id"] or row["player_name"])
                or (not include_estimated and row.get("as_of_method") == "estimated")):
            continue
        identity = row["player_id"] or row["player_name"]
        order = (row["available"], row["collected_at"], row["run_id"])
        if identity not in latest or order > latest[identity][0]:
            latest[identity] = order, row
    return [row for _, row in latest.values()]


def _injury_counts(visible):
    if not visible:
        return (None, None, None)
    counts = dict.fromkeys(UNIT_NAMES, 0)
    for row in visible:
        unit = UNITS.get((row["position"] or "").strip().upper())
        status = (row["report_status"] or "").strip().lower()
        practice = (row["practice_status"] or "").strip().lower()
        if unit and (status in {"out", "doubtful", "questionable"} or practice in {
            "limited participation in practice", "did not participate in practice",
        }):
            counts[unit] += 1
    return tuple(counts[unit] for unit in UNIT_NAMES)


def injured_units(rows, cutoff, *, include_estimated=True):
    return _injury_counts(_visible_injuries(rows, cutoff, include_estimated))


def _weather(db, games):
    rows = records(db.sql(f"""
        SELECT game_id,temperature_f,wind_mph,weather_at,collected_at,run_id,{AVAILABILITY} AS available
        FROM weather WHERE kind='forecast' AND as_of IS NOT NULL
          AND try_cast(left(game_id,4) AS INTEGER) BETWEEN {WARMUP_START} AND {LAST_SEASON}
    """))
    games_by_id = {game["game_id"]: game for game in games}
    forecasts = {}
    for row in rows:
        game = games_by_id.get(row["game_id"])
        if (game is None or game["roof"] not in {"outdoors", "open"} or row["available"] >= game["cutoff"]
                or row["weather_at"] is None or abs(row["weather_at"] - game["kickoff"]) >= timedelta(hours=1)):
            continue
        order = (row["available"], row["collected_at"], row["run_id"])
        if row["game_id"] not in forecasts or order > forecasts[row["game_id"]][0]:
            forecasts[row["game_id"]] = order, row
    return {key: item[1] for key, item in forecasts.items()}


def _eligible(game, cutoff, key):
    return (game["season"], game["week"]) < key and max(
        game["label_at"], game["schedule_at"], game["kickoff"]
    ) < cutoff


def _history_state(games, cutoff, key):
    ratings, previous, qb_residuals = Elo(), defaultdict(list), defaultdict(list)
    eligible = [game for game in games if _eligible(game, cutoff, key)]
    eligible.sort(key=lambda row: (max(row["label_at"], row["schedule_at"]), row["kickoff"], row["game_id"]))
    for game in eligible:
        home, away = franchise(game["home_team"]), franchise(game["away_team"])
        forecast = ratings.forecast(home, away, game["location"])
        residue = max(-28, min(28, game["home_score"] - game["away_score"] - forecast["margin"]))
        for team, starter, sign in [(home, game["home_qb"], 1), (away, game["away_qb"], -1)]:
            previous[team].append((game["kickoff"], game["game_id"], starter))
            if starter:
                qb_residuals[starter].append(sign * residue)
        ratings.add({**game, "available_at": max(game["label_at"], game["schedule_at"])})
    for past in previous.values():
        past.sort()
    return ratings, previous, qb_residuals


def _epa_average(past, cutoff, team, side, plays):
    totals = [plays.get((game, team, side)) for _, game, _ in past[-8:]]
    eligible = [(count, epa) for count, epa, _ in (row for row in totals if row and row[2] < cutoff)]
    return sum(epa for _, epa in eligible) / sum(count for count, _ in eligible) if eligible else None


def _diff(left, right):
    return left - right if left is not None and right is not None else None


def _team_features(game, team, previous, qbs, plays, injuries):
    cutoff = game["cutoff"]
    past = previous[team]
    rest = min(21, (game["kickoff"] - past[-1][0]).total_seconds() / 86400) if past else None
    history_qbs = [row[2] for row in past[-2:]]
    qb_change = int(history_qbs[-1] != history_qbs[-2]) if len(history_qbs) == 2 and all(history_qbs) else None
    qb_prior = qbs.get(past[-1][2], []) if past else []
    net_epa = _diff(_epa_average(past, cutoff, team, "off", plays), _epa_average(past, cutoff, team, "def", plays))
    rows = injuries[(game["season"], game["week"], team)]
    visible = _visible_injuries(rows, cutoff, True)
    values = (net_epa, rest, qb_change, *_injury_counts(visible),
              *injured_units(rows, cutoff, include_estimated=False),
              sum(qb_prior) / (len(qb_prior) + 12))
    return values, sum(row.get("as_of_method") == "estimated" for row in visible)


INJURY_FEATURES = ("injury_offense", "injury_defense", "injury_special")
DATED_INJURY_FEATURES = tuple(f"{name}_dated" for name in INJURY_FEATURES)
FEATURES = ("epa", "rest", "qb_change", *INJURY_FEATURES, *DATED_INJURY_FEATURES, "qb_margin")


def build(db, data_dir):
    games, snapshot_times = _game_rows(db, data_dir)
    plays, play_timestamps = _epa(db)
    injury_rows = _bounded_rows(db, "injuries", f"*, {AVAILABILITY} AS available", "AND as_of IS NOT NULL")
    injuries = defaultdict(list)
    for row in injury_rows:
        team = franchise({"JAC": "JAX", "WSH": "WAS"}.get(row["team"], row["team"]))
        injuries[(row["season"], row["week"], team)].append(row)
    forecasts = _weather(db, games)
    games.sort(key=lambda game: (game["season"], game["week"], game["kickoff"], game["game_id"]))
    panel = []
    active_week = None
    for game in games:
        if game["schedule_at"] >= game["cutoff"] or game["market_probability"] is None:
            continue
        key = (game["season"], game["week"])
        if active_week != key:
            rating, previous, qbs = _history_state(games, game["fold_cutoff"], key)
            active_week = key
        home, away = (franchise(game[f"{side}_team"]) for side in ("home", "away"))
        values, estimated_counts = zip(*(
            _team_features(game, team, previous, qbs, plays, injuries) for team in (home, away)
        ))
        forecast = rating.forecast(home, away, game["location"])
        weather = forecasts.get(game["game_id"], {})
        panel.append({
            **{k: game[k] for k in ("game_id", "season", "week", "kickoff", "cutoff", "fold_cutoff", "label_at", "target",
                                      "market_probability", "market_at")},
            **dict(zip(FEATURES, (_diff(x, y) for x, y in zip(*values)))),
            "elo_probability": forecast["home_probability"],
            "elo_gap": forecast["home_rating"] - forecast["away_rating"],
            "home_field": int(game["location"] != "Neutral"),
            "outdoor": int(game["roof"] in {"outdoors", "open"}),
            "estimated_injury_reports": sum(estimated_counts),
            "temperature_f": weather.get("temperature_f"), "wind_mph": weather.get("wind_mph"),
        })
    frame = pd.DataFrame(panel)
    if frame.empty or frame["season"].max() > LAST_SEASON:
        raise ValueError("Research panel must be nonempty and exclude the holdout")
    metadata = {
        "latest_source_capture_utc": max(
            snapshot_times + play_timestamps + [r["collected_at"] for r in injury_rows]
            + [r["collected_at"] for r in forecasts.values()]
        ).isoformat(),
        "schedule_final_games": len(games), "panel_games": len(frame),
        "weather_forecasts_at_freeze": len(forecasts),
    }
    return frame, metadata
