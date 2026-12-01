"""Schedule and account for pregame odds requests in the existing local database."""

import json
import logging
import os
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

import duckdb
from dotenv import dotenv_values
from ..collection_lock import flush_skips, writer_lock

from ..predict import add_quote, records
from ..prediction_store import initialize
from . import odds_feed
from .common import utc_now

LOGGER = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_requests (
    request_id VARCHAR PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ,
    purpose VARCHAR NOT NULL, status VARCHAR NOT NULL, credits INTEGER NOT NULL,
    provider_remaining INTEGER, retry_at TIMESTAMPTZ, quote_count INTEGER DEFAULT 0,
    detail VARCHAR
);
CREATE TABLE IF NOT EXISTS odds_final_windows (
    kickoff TIMESTAMPTZ PRIMARY KEY, request_id VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS odds_audit_cursor (
    id INTEGER PRIMARY KEY CHECK (id=1), checked_through TIMESTAMPTZ NOT NULL
);
"""


@dataclass(frozen=True)
class Settings:
    routine_interval_hours: int = 12
    final_window_minutes: int = 3
    rolling_credit_limit: int = 450
    routine_credit_limit: int = 240
    markets: tuple = ("h2h", "spreads", "totals")
    bookmakers: tuple = ("draftkings", "fanduel", "betmgm")

    def __post_init__(self):
        if (not 0 < self.routine_credit_limit < self.rolling_credit_limit <= 500
                or not 1 <= self.final_window_minutes <= 15 or self.routine_interval_hours < 1):
            raise ValueError("Invalid odds request budget or collection interval.")
        if (not self.markets or len(set(self.markets)) != len(self.markets)
                or not set(self.markets) <= odds_feed.SUPPORTED_MARKETS or not self.bookmakers
                or any(not isinstance(name, str) or not name for name in self.bookmakers)):
            raise ValueError("Invalid odds markets or bookmaker priority.")


def collect(project, config, *, clock=utc_now, fetch=odds_feed.fetch):
    key = os.environ.get("ODDS_API_KEY", "").strip()
    if not key:
        path = project / ".env"
        if path.is_file():
            key = (dotenv_values(path, interpolate=False).get("ODDS_API_KEY") or "").strip()
    if not key:
        LOGGER.info("Odds collection skipped because ODDS_API_KEY is unset.")
        return True
    data = project / "data"
    database = data / "lab.duckdb"
    if not database.is_file():
        LOGGER.info("Odds collection skipped until the NFL schedule has been collected.")
        return True
    settings = Settings(**config)
    with writer_lock(data, ["odds"]):
        with duckdb.connect(str(database)) as db:
            db.execute("SET TimeZone='UTC'")
            db.execute(SCHEMA)
            initialize(db)
            flush_skips(db, data)
            return _poll(db, data, key, settings, clock, fetch)


def _warn_missed_windows(db, now):
    previous = db.execute("SELECT checked_through FROM odds_audit_cursor WHERE id=1").fetchone()
    if previous is None:
        db.execute("INSERT INTO odds_audit_cursor VALUES (1, ?)", [now])
        return
    if previous[0] >= now:
        return
    missed = db.execute("""
        WITH latest_schedule AS (
            SELECT game_id,kickoff FROM schedules WHERE as_of <= $now
              AND (published_at IS NULL OR published_at <= $now)
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        )
        SELECT s.kickoff,string_agg(s.game_id, ', ' ORDER BY s.game_id)
        FROM latest_schedule s LEFT JOIN odds_final_windows f USING (kickoff)
        WHERE s.kickoff > $previous AND s.kickoff <= $now AND f.kickoff IS NULL
          AND EXISTS (
              SELECT 1 FROM schedules known WHERE known.game_id=s.game_id AND known.kickoff=s.kickoff
                AND known.as_of < s.kickoff
                AND (known.published_at IS NULL OR known.published_at < s.kickoff)
          )
        GROUP BY s.kickoff ORDER BY s.kickoff
    """, {"now": now, "previous": previous[0]}).fetchall()
    for kickoff, games in missed:
        LOGGER.warning(
            "Missed final pre-kickoff odds pull for %s (kickoff %s UTC). "
            "No successful final response was received before kickoff. Check task history, "
            "Windows sleep settings, and the preceding odds log entries.",
            games, kickoff.strftime("%Y-%m-%d %H:%M:%S"),
        )
    db.execute("UPDATE odds_audit_cursor SET checked_through=? WHERE id=1", [now])


def _plan(db, now, settings):
    games = records(db.execute("""
        WITH schedule AS (
            SELECT game_id, home_team, away_team, kickoff FROM schedules
            WHERE as_of <= ? AND (published_at IS NULL OR published_at <= ?)
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        )
        SELECT * FROM schedule WHERE kickoff > ? AND kickoff <= ?
    """, [now, now, now, now + timedelta(days=8)]))
    if not games:
        return None, [], games
    completed = {row[0] for row in db.execute("""
        SELECT kickoff FROM odds_final_windows WHERE kickoff > ? AND kickoff <= ?
    """, [now, now + timedelta(minutes=settings.final_window_minutes)]).fetchall()}
    windows = sorted({item["kickoff"] for item in games
                      if item["kickoff"] <= now + timedelta(minutes=settings.final_window_minutes)
                      and item["kickoff"] not in completed})
    if windows:
        return "final", windows, games
    recent = db.execute("SELECT max(started_at) FROM odds_requests WHERE status='success'").fetchone()[0]
    if recent is None or recent <= now - timedelta(hours=settings.routine_interval_hours):
        return "routine", [], games
    return None, [], games


def _blocked(db, now, settings, purpose):
    last = db.execute("""
        SELECT started_at,retry_at FROM odds_requests ORDER BY started_at DESC LIMIT 1
    """).fetchone()
    if last and ((last[1] and last[1] > now) or last[0] > now - timedelta(seconds=60)):
        return "cooldown"
    recent_usage = db.execute("""
        SELECT coalesce(sum(credits),0), coalesce(sum(credits) FILTER (WHERE purpose='routine'),0)
        FROM odds_requests WHERE started_at >= ?
    """, [now - timedelta(days=31)]).fetchone()
    price = len(settings.markets)
    if recent_usage[0] + price > settings.rolling_credit_limit:
        return "local rolling credit limit"
    if purpose == "routine" and recent_usage[1] + price > settings.routine_credit_limit:
        return "routine credit limit"
    remote = db.execute("""
        SELECT provider_remaining FROM odds_requests WHERE ended_at > ? AND provider_remaining IS NOT NULL
        ORDER BY ended_at DESC LIMIT 1
    """, [now - timedelta(hours=24)]).fetchone()
    if remote and remote[0] < price:
        return "provider quota"
    return None


def _header_int(headers, name):
    try:
        return max(0, int(headers.get(name)))
    except (TypeError, ValueError):
        return None


def _poll(db, data, key, settings, clock, fetch):
    started = clock()
    _warn_missed_windows(db, started)
    purpose, windows, games = _plan(db, started, settings)
    if purpose is None:
        return True
    reason = _blocked(db, started, settings, purpose)
    if reason:
        if reason != "cooldown":
            LOGGER.info("Odds %s pull skipped because of %s.", purpose, reason)
        return True
    identity = uuid4().hex
    price = len(settings.markets)
    # Reserve credits durably before network I/O, including for interrupted requests.
    db.execute("""
        INSERT INTO odds_requests (request_id,started_at,purpose,status,credits)
        VALUES (?, ?, ?, 'reserved', ?)
    """, [identity, started, purpose, price])
    try:
        events, headers = fetch(key, settings.markets)
    except odds_feed.RequestFailed as error:
        captured = clock()
        pause = odds_feed.retry_seconds(error.headers.get("Retry-After"), captured, error.pause)
        used = _header_int(error.headers, "x-requests-last")
        remaining = _header_int(error.headers, "x-requests-remaining")
        db.execute("""
            UPDATE odds_requests SET status='failed', ended_at=?, retry_at=?,
                credits=?, provider_remaining=?, detail=? WHERE request_id=?
        """, [captured, captured + timedelta(seconds=pause), used if used is not None else price,
              remaining, str(error), identity])
        _warn_missed_windows(db, captured)
        LOGGER.warning("Odds %s pull failed (%s).", purpose, error)
        return False
    captured = clock()
    used = _header_int(headers, "x-requests-last")
    remaining = _header_int(headers, "x-requests-remaining")
    raw = data / "raw" / "odds"
    raw.mkdir(parents=True, exist_ok=True)
    archive = raw / f"{identity}.json"
    staged = archive.with_suffix(".tmp")
    staged.write_text(json.dumps({"source": "the-odds-api", "request_id": identity,
                                  "purpose": purpose, "collected_at": captured.isoformat(), "events": events}),
                      encoding="utf-8")
    staged.replace(archive)
    db.begin()
    try:
        added = _save_quotes(db, events, games, settings, captured)
        for kickoff in windows:
            if captured < kickoff:
                db.execute("INSERT INTO odds_final_windows VALUES (?, ?) ON CONFLICT DO NOTHING", [kickoff, identity])
        db.execute("""
            UPDATE odds_requests SET status='success', ended_at=?, credits=?,
                provider_remaining=?, quote_count=? WHERE request_id=?
        """, [captured, used if used is not None else price, remaining, added, identity])
        db.commit()
    except BaseException:
        db.rollback()
        raise
    _warn_missed_windows(db, captured)
    LOGGER.info("Odds %s pull saved %d pregame quote(s).", purpose, added)
    return True


def _save_quotes(db, events, games, settings, captured):
    saved = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        home = odds_feed.TEAMS.get(event.get("home_team"))
        away = odds_feed.TEAMS.get(event.get("away_team"))
        commence = odds_feed.timestamp(event.get("commence_time"))
        if not home or not away or commence is None or commence <= captured:
            continue
        matches = [game for game in games if game["home_team"] == home and game["away_team"] == away
                   and game["kickoff"] > captured
                   and abs(game["kickoff"] - commence) <= timedelta(minutes=15)]
        if len(matches) != 1:
            continue
        game = matches[0]
        item = odds_feed.quote(event, settings.bookmakers, captured, game["kickoff"])
        if not item:
            continue
        duplicate = db.execute("""
            SELECT 1 FROM market_quotes WHERE game_id=? AND source=? AND quoted_at=?
                AND spread IS NOT DISTINCT FROM ? AND total IS NOT DISTINCT FROM ?
                AND home_moneyline IS NOT DISTINCT FROM ? AND away_moneyline IS NOT DISTINCT FROM ?
        """, [game["game_id"], item["source"], item["quoted_at"], item.get("spread"), item.get("total"),
              item.get("home_moneyline"), item.get("away_moneyline")]).fetchone()
        if not duplicate:
            add_quote(db, game_id=game["game_id"], now=captured, **item)
            saved += 1
    return saved
