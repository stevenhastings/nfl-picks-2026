from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError

import duckdb
import pytest

from nfl_lab.collectors import odds, odds_feed
from nfl_lab.storage.store import initialize

KICKOFF = datetime(2026, 12, 6, 18, tzinfo=UTC)
GAME_ID = "2026_13_BUF_NE"


def _schedule(project, *, lead=timedelta(days=2)):
    folder = project / "data"
    folder.mkdir()
    path = folder / "lab.duckdb"
    with duckdb.connect(str(path)) as db:
        initialize(db)
        capture = KICKOFF - lead
        db.execute("""
            INSERT INTO schedules (game_id,season,week,home_team,away_team,kickoff,
                run_id,source,collected_at,ingest_mode,as_of)
            VALUES (?, 2026,13,'NE','BUF',?,'test','fixture',?,'live',?)
        """, [GAME_ID, KICKOFF, capture, capture])
    return path


def _event(now, spread):
    home = "New England Patriots"
    away = "Buffalo Bills"
    return {
        "home_team": home, "away_team": away, "commence_time": KICKOFF.isoformat(),
        "bookmakers": [{
            "key": "draftkings", "last_update": (now - timedelta(seconds=30)).isoformat(),
            "markets": [
                {"key": "h2h", "outcomes": [{"name": home, "price": -145}, {"name": away, "price": 130}]},
                {"key": "spreads", "outcomes": [{"name": home, "point": spread}, {"name": away, "point": -spread}]},
                {"key": "totals", "outcomes": [{"name": "Over", "point": 45.5}, {"name": "Under", "point": 45.5}]},
            ],
        }],
    }


def test_odds_skips_cleanly_without_key(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    caplog.set_level("INFO")
    assert odds.collect(tmp_path, {}, fetch=lambda *_: pytest.fail("unexpected request"))
    assert "ODDS_API_KEY is unset" in caplog.text
    assert not (tmp_path / "data").exists()


def test_odds_routine_and_final_pulls_feed_frozen_market(tmp_path, monkeypatch):
    from nfl_lab.predict import freeze_quote

    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    (tmp_path / ".env").write_text('ODDS_API_KEY="fixture-key"\n', encoding="utf-8")
    db_path = _schedule(tmp_path)
    now = KICKOFF - timedelta(hours=10)
    requests = []

    def fetch(key, markets):
        assert key == "fixture-key" and set(markets) == {"h2h", "spreads", "totals"}
        requests.append(now)
        return [_event(now, -2.5 if len(requests) == 1 else -3)], {
            "x-requests-last": "3", "x-requests-remaining": "490",
        }

    assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=fetch)
    now = KICKOFF - timedelta(hours=2)
    assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=fetch)
    with duckdb.connect(str(db_path)) as db:
        assert freeze_quote(db, GAME_ID, now)["spread"] == 2.5

    now = KICKOFF - timedelta(minutes=2)
    assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=fetch)
    now = KICKOFF - timedelta(minutes=1)
    assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=fetch)
    assert len(requests) == 2
    with duckdb.connect(str(db_path)) as db:
        assert db.sql("SELECT purpose,credits FROM odds_requests ORDER BY started_at").fetchall() == [
            ("routine", 3), ("final", 3),
        ]
        assert db.sql("SELECT count(*) FROM odds_final_windows").fetchone() == (1,)
        quote = freeze_quote(db, GAME_ID, now)
        assert (quote["spread"], quote["total"], quote["home_moneyline"]) == (3, 45.5, -145)
        assert freeze_quote(db, GAME_ID, KICKOFF - timedelta(hours=2))["spread"] == 2.5
    snapshots = list((tmp_path / "data" / "raw" / "odds").glob("*.json"))
    assert len(snapshots) == 2
    assert all("fixture-key" not in path.read_text(encoding="utf-8") for path in snapshots)


@pytest.mark.parametrize(
    "credits,kind,pulls",
    [(240, "routine", 0), (240, "final", 1), (450, "final", 0)],
)
def test_rolling_budget_reserves_final_credits(tmp_path, monkeypatch, credits, kind, pulls):
    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    db_path = _schedule(tmp_path)
    with duckdb.connect(str(db_path)) as db:
        db.execute(odds.SCHEMA)
        db.execute("""
            INSERT INTO odds_requests (request_id,started_at,purpose,status,credits)
            VALUES ('old',?,'routine','success',?)
        """, [KICKOFF-timedelta(days=1), credits])
    now = KICKOFF - (timedelta(hours=2) if kind == "routine" else timedelta(minutes=2))
    calls = []
    assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=lambda *_: (calls.append(now) or [], {}))
    assert len(calls) == pulls


def test_odds_transport_redacts_auth_error(monkeypatch):
    class Rejected:
        def open(self, request, timeout):
            assert "apiKey=private-value" in request.full_url
            raise HTTPError(request.full_url, 401, "private-value", {}, None)

    monkeypatch.setattr(odds_feed, "build_opener", lambda *_: Rejected())
    with pytest.raises(odds_feed.RequestFailed, match="^provider HTTP 401$"):
        odds_feed.fetch("private-value", ("h2h",))


def test_provider_retry_after_prevents_immediate_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    path = _schedule(tmp_path)
    now = KICKOFF - timedelta(hours=2)

    def throttled(*_):
        raise odds_feed.RequestFailed("provider HTTP 429", {"Retry-After": "300", "x-requests-last": "0"})

    assert not odds.collect(tmp_path, {}, clock=lambda: now, fetch=throttled)
    assert odds.collect(tmp_path, {}, clock=lambda: now+timedelta(minutes=2),
                        fetch=lambda *_: pytest.fail("unexpected retry"))
    with duckdb.connect(str(path)) as db:
        assert db.sql("SELECT credits,status,retry_at FROM odds_requests").fetchone() == (
            0, "failed", now+timedelta(minutes=5),
        )


def test_response_received_at_kickoff_is_excluded_from_pregame_quotes(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    path = _schedule(tmp_path)
    started = KICKOFF - timedelta(minutes=2)
    ticks = iter((started, KICKOFF))
    assert odds.collect(tmp_path, {}, clock=lambda: next(ticks),
                        fetch=lambda *_: ([_event(started, -3)], {}))
    assert f"Missed final pre-kickoff odds pull for {GAME_ID}" in caplog.text
    with duckdb.connect(str(path)) as db:
        assert db.sql("SELECT count(*) FROM market_quotes").fetchone() == (0,)
        assert db.sql("SELECT count(*) FROM odds_final_windows").fetchone() == (0,)
        assert db.sql("SELECT purpose,credits FROM odds_requests").fetchone() == ("final", 3)


def test_resumed_odds_task_reports_missed_window_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    _schedule(tmp_path)
    before_sleep = KICKOFF - timedelta(hours=4)
    assert odds.collect(tmp_path, {}, clock=lambda: before_sleep, fetch=lambda *_: ([], {}))
    for now in (KICKOFF + timedelta(minutes=10), KICKOFF + timedelta(days=1)):
        assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=lambda *_: pytest.fail("late request"))
    assert caplog.text.count("Missed final pre-kickoff odds pull") == 1
    assert f"{GAME_ID} (kickoff 2026-12-06 18:00:00 UTC)" in caplog.text


def test_successful_final_window_does_not_warn_after_kickoff(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    _schedule(tmp_path)
    before = KICKOFF - timedelta(minutes=2)
    assert odds.collect(tmp_path, {}, clock=lambda: before, fetch=lambda *_: ([_event(before, -3)], {}))
    assert odds.collect(tmp_path, {}, clock=lambda: KICKOFF+timedelta(minutes=1),
                        fetch=lambda *_: pytest.fail("late request"))
    assert "Missed final pre-kickoff odds pull" not in caplog.text


def test_midweek_and_final_raw_responses_preserve_an_unchanged_book_line(tmp_path, monkeypatch):
    import json

    from nfl_lab.predict import freeze_quote

    monkeypatch.setenv("ODDS_API_KEY", "fixture")
    db_path = _schedule(tmp_path, lead=timedelta(days=3))
    midweek = KICKOFF - timedelta(hours=54)
    final = KICKOFF - timedelta(minutes=2)
    unchanged = _event(midweek, -2.5)
    for now in (midweek, final):
        assert odds.collect(tmp_path, {}, clock=lambda: now, fetch=lambda *_: ([unchanged], {}))
    paths = (tmp_path / "data" / "raw" / "odds").glob("*.json")
    captures = {item["purpose"]: item for item in (json.loads(path.read_text()) for path in paths)}
    assert captures["routine"]["collected_at"] == midweek.isoformat()
    assert captures["final"]["collected_at"] == final.isoformat()
    assert captures["routine"]["events"] == captures["final"]["events"] == [unchanged]
    with duckdb.connect(str(db_path)) as db:
        assert freeze_quote(db, GAME_ID, KICKOFF - timedelta(hours=48))["spread"] == 2.5
        assert db.sql("SELECT count(*) FROM market_quotes").fetchone() == (1,)
        assert db.sql("SELECT count(*) FROM odds_final_windows").fetchone() == (1,)
        assert db.sql("SELECT sum(credits) FROM odds_requests").fetchone() == (6,)
