"""Create immutable predictions using only inputs available at the feature cutoff."""

import json
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from .baselines import ELO_VERSION, MARKET_VERSION, Elo, call, market_probability
from .collectors.common import utc_now

AS_OF = "{alias}.as_of < $cutoff AND ({alias}.published_at IS NULL OR {alias}.published_at < $cutoff)"
LATEST = "row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC, run_id DESC) = 1"


def records(cursor):
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, values)) for values in cursor.fetchall()]


def history(db, cutoff):
    schedule_filter = AS_OF.format(alias="s")
    result_filter = AS_OF.format(alias="r")
    return records(db.execute(f"""
        WITH lineup AS (
            SELECT * FROM schedules s WHERE {schedule_filter} AND kickoff < $cutoff
            QUALIFY {LATEST}
        ), settled AS (
            SELECT * FROM results r WHERE {result_filter}
            QUALIFY {LATEST}
        )
        SELECT s.game_id, s.season, s.week, home_team, away_team, location, home_score, away_score,
            greatest(s.as_of, r.as_of, s.published_at, r.published_at) AS available_at
        FROM lineup s JOIN settled r USING (game_id)
        ORDER BY available_at, s.kickoff, s.game_id
    """, {"cutoff": cutoff}))


def rating_at(db, cutoff):
    rating = Elo()
    for row in history(db, cutoff):
        rating.add(row)
    return rating


def freeze_quote(db, game_id, cutoff):
    quotes = records(db.execute("""
        SELECT quote_id, source, quoted_at, collected_at, spread, total, home_moneyline, away_moneyline
        FROM market_quotes
        WHERE game_id=? AND quoted_at < ? AND collected_at < ?
        ORDER BY quoted_at DESC, collected_at DESC, quote_id DESC LIMIT 1
    """, [game_id, cutoff, cutoff]))
    return quotes[0] if quotes else {}


def freeze(db, *, season=None, week=None, due=False, now=None):
    now = now if now is not None else utc_now()
    where = AS_OF.format(alias="s")
    games = records(db.execute(f"""
        WITH schedule AS (
            SELECT * FROM schedules s WHERE {where}
            QUALIFY {LATEST}
        )
        SELECT * FROM schedule WHERE kickoff IS NOT NULL
          AND ($season::INTEGER IS NULL OR season=$season)
          AND ($week::INTEGER IS NULL OR week=$week)
          AND (NOT $due OR (kickoff > $cutoff AND kickoff <= $cutoff + INTERVAL '2 hours'))
        ORDER BY kickoff, game_id
    """, {"cutoff": now, "season": season, "week": week, "due": due}))

    models = {row for row in db.sql("""
        SELECT game_id, model_id FROM predictions WHERE official_slot=1
    """).fetchall()}
    ratings = {}
    counts = {"official": 0, "late": 0, "without_market": 0, "games": len(games)}
    for game in games:
        game_id = game["game_id"]
        kickoff = game["kickoff"]
        late = now >= kickoff
        cutoff = min(kickoff, now)
        need_elo = late or (game_id, "elo") not in models
        need_market = late or (game_id, "market") not in models
        if not (need_elo or need_market):
            continue
        quote = freeze_quote(db, game_id, cutoff)
        if need_elo:
            if cutoff not in ratings:
                ratings[cutoff] = rating_at(db, cutoff)
            elo = ratings[cutoff].forecast(game["home_team"], game["away_team"], game["location"])
            _insert(db, game, now, cutoff, "elo", ELO_VERSION, elo, quote)
            counts["late" if late else "official"] += 1
        if need_market:
            probability = market_probability(quote)
            if probability is None:
                counts["without_market"] += 1
                continue
            market = {"home_probability": probability, "margin": quote.get("spread"), "total": quote.get("total")}
            _insert(db, game, now, cutoff, "market", MARKET_VERSION, market, quote)
            counts["late" if late else "official"] += 1
    return counts


def _insert(db, game, now, cutoff, model, version, forecast, quote):
    late = now >= game["kickoff"]
    provenance = json.dumps({
        "schedule": {key: game[key] for key in (
            "game_id", "kickoff", "home_team", "away_team", "location", "stadium_id", "run_id", "as_of"
        )},
        "cutoff": cutoff, "model": model, "version": version, "forecast": forecast,
        "pregame_quote": quote,
    }, sort_keys=True, default=str)
    db.execute("""
        INSERT INTO predictions (
            prediction_id, game_id, season, week, home_team, away_team, kickoff, frozen_at, model_id,
            model_version, home_win_probability, projected_margin, projected_total, spread_call, total_call,
            freeze_spread, freeze_total, freeze_home_moneyline, freeze_away_moneyline, market_quote_id,
            feature_cutoff, inputs_hash, inputs_json, is_late, official_slot
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, [
        uuid4().hex, game["game_id"], game["season"], game["week"], game["home_team"], game["away_team"],
        game["kickoff"], now, model, version, forecast["home_probability"], forecast["margin"], forecast["total"],
        call(forecast["margin"], quote.get("spread"), "home", "away"),
        call(forecast["total"], quote.get("total"), "over", "under"),
        quote.get("spread"), quote.get("total"), quote.get("home_moneyline"), quote.get("away_moneyline"),
        quote.get("quote_id"), cutoff, sha256(provenance.encode()).hexdigest(), provenance, late, None if late else 1,
    ])


def add_quote(db, *, game_id, quoted_at, source, spread=None, total=None,
              home_moneyline=None, away_moneyline=None, now=None):
    from math import isfinite

    now = now if now is not None else utc_now()
    if quoted_at.utcoffset() is None or quoted_at > now:
        raise ValueError("Quote time must be timezone-aware and no later than collection.")
    if not source.strip() or all(x is None for x in (spread, total, home_moneyline, away_moneyline)):
        raise ValueError("Provide a source and at least one market value.")
    if any(x is not None and not isfinite(x) for x in (spread, total)):
        raise ValueError("Spread and total must be finite.")
    if total is not None and total <= 0:
        raise ValueError("Total must be positive.")
    if any(x is not None and abs(x) < 100 for x in (home_moneyline, away_moneyline)):
        raise ValueError("American moneyline magnitude must be at least 100.")
    kickoff = db.execute("""
        SELECT kickoff FROM schedules WHERE game_id=? ORDER BY collected_at DESC,run_id DESC LIMIT 1
    """, [game_id]).fetchone()
    if not kickoff or kickoff[0] is None or quoted_at >= kickoff[0]:
        raise ValueError("The quote must predate kickoff for a known game.")
    quote_id = uuid4().hex
    db.execute("INSERT INTO market_quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        quote_id, game_id, quoted_at, now, source, spread, total, home_moneyline, away_moneyline,
    ])
    return quote_id
