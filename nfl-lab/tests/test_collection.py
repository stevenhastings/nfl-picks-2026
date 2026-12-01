import csv
import json
from datetime import UTC, datetime, timedelta
from shutil import copyfile
from urllib.parse import urlparse

import duckdb
import pytest

from nfl_lab import collection
from nfl_lab.cli import main
from nfl_lab.collectors import weather
from nfl_lab.collectors.common import Context, Records, SCHEDULE_URL
from nfl_lab.storage.store import observations_before

NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)


def game(game_id="2026_12_BUF_NE", **overrides):
    return {
        "game_id": game_id, "season": "2026", "week": "12", "game_type": "REG",
        "gameday": "2026-11-29", "gametime": "13:00", "home_team": "NE",
        "away_team": "BUF", "home_score": "0", "away_score": "21",
        "stadium_id": "BOS00", "stadium": "Gillette Stadium", "roof": "outdoors",
        "temp": "45", "wind": "10", "spread_line": "", "total_line": "",
        "home_moneyline": "", "away_moneyline": "", **overrides,
    }


def fixtures(tmp_path, rows):
    schedules = tmp_path / "source.csv"
    with schedules.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)

    pbp = tmp_path / "source.parquet"
    with duckdb.connect() as db:
        db.sql("""
            SELECT '2026_12_BUF_NE' AS game_id, 1 AS play_id, 2026 AS season,
                12 AS week, 'pass' AS play_type, 'BUF' AS posteam, 'NE' AS defteam,
                0.5 AS epa, 10 AS yards_gained, 'Completed pass' AS "desc",
                'kept in the raw snapshot' AS extra_source_field
        """).write_parquet(str(pbp))

    def fetch(url, target):
        copyfile(schedules if url == SCHEDULE_URL else pbp, target)

    return fetch


def run(data, names, **options):
    return collection.collect(names, data, start_season=2026, end_season=2026, backoff=0, **options)


def test_all_collectors_preserve_source_and_utc_in_both_stores(tmp_path):
    data = tmp_path / "data"
    indoor = game("2026_12_MIN_DET", stadium_id="DET00", stadium="Ford Field", roof="dome")
    fetch = fixtures(tmp_path, [game(), indoor])
    original_collectors = ["schedules", "results", "stadiums", "weather", "play_by_play"]
    assert run(data, original_collectors, fetch=fetch)

    with duckdb.connect(str(data / "lab.duckdb")) as db:
        assert db.sql("SELECT status, count(*) FROM collection_runs GROUP BY status").fetchall() == [
            ("succeeded", 5),
        ]
        for name in original_collectors:
            rows, valid = db.sql(f"""
                SELECT count(*), count(*) FILTER (
                    WHERE source <> '' AND collected_at IS NOT NULL AND published_at IS NULL
                ) FROM {name}
            """).fetchone()
            assert rows > 0 and rows == valid
            for snapshot in (data / "raw" / name).glob("*/*.parquet"):
                assert db.read_parquet(str(snapshot)).filter(
                    "source IS NULL OR source = '' OR collected_at IS NULL"
                ).count("*").fetchone() == (0,)
        assert db.sql("SELECT home_score FROM results WHERE game_id = '2026_12_BUF_NE'").fetchone() == (0,)
        assert db.sql("SELECT kickoff FROM schedules LIMIT 1").fetchone()[0] == datetime(
            2026, 11, 29, 18, tzinfo=UTC
        )
        assert db.sql("SELECT game_id FROM weather").fetchall() == [("2026_12_BUF_NE",)]
        raw = data / db.sql("SELECT raw_snapshot FROM play_by_play").fetchone()[0]
        assert db.read_parquet(str(raw)).select("extra_source_field").fetchone() == (
            "kept in the raw snapshot",
        )


def test_corrections_append_and_point_in_time_excludes_late_inputs(tmp_path, monkeypatch):
    data = tmp_path / "data"

    def corrected_records(_):
        yield Records("initial", NOW - timedelta(seconds=1), [game()])
        yield Records("correction", NOW, [game(home_score="7")])
        yield Records("future collection", NOW + timedelta(seconds=1), [game(home_score="10")])
        yield Records("late publication", NOW - timedelta(seconds=1), [game(home_score="14")], NOW)

    monkeypatch.setitem(collection.COLLECTORS, "results", corrected_records)
    assert run(data, ["results"])
    with duckdb.connect(str(data / "lab.duckdb")) as db:
        assert db.sql("SELECT home_score FROM results ORDER BY home_score").fetchall() == [(0,), (7,), (10,), (14,)]
        assert db.sql("SELECT published_at FROM results WHERE home_score = 14").fetchone() == (NOW,)
        eligible = observations_before(db, "results", NOW).fetchall()
        assert len(eligible) == 1 and "initial" in eligible[0]
    assert len(list((data / "raw" / "results").glob("*/*.parquet"))) == 4


def test_failed_attempts_back_off_and_preserve_raw_without_partial_clean_rows(tmp_path, monkeypatch):
    calls = []

    def fail_after_collecting(_):
        yield Records("fixture", NOW, [game()])
        raise OSError("service unavailable")

    monkeypatch.setitem(collection.COLLECTORS, "schedules", fail_after_collecting)
    monkeypatch.setattr(collection, "sleep", calls.append)
    assert not collection.collect(["schedules"], tmp_path, start_season=2026, end_season=2026, backoff=2)
    assert calls == [2, 4, 8]
    with duckdb.connect(str(tmp_path / "lab.duckdb")) as db:
        attempts = db.sql("""
            SELECT attempt, ended_at, status, row_count, error, snapshot_dir
            FROM collection_runs ORDER BY attempt
        """).fetchall()
        assert db.sql("SELECT count(*) FROM schedules").fetchone() == (0,)
    assert len(attempts) == 4
    for number, row in enumerate(attempts, 1):
        attempt, ended_at, status, row_count, error, snapshot_dir = row
        assert attempt == number and ended_at is not None
        assert status == "failed" and row_count == 0 and "service unavailable" in error
        assert (tmp_path / snapshot_dir / "000.parquet").is_file()


def test_load_failure_rolls_back_all_clean_rows_and_retries(tmp_path, monkeypatch):
    calls = 0

    def sometimes_invalid(_):
        nonlocal calls
        calls += 1
        yield Records("fixture", NOW, [game()])
        if calls == 1:
            yield Records("fixture", NOW, [game(home_score="invalid")])

    monkeypatch.setitem(collection.COLLECTORS, "results", sometimes_invalid)
    assert run(tmp_path, ["results"])
    with duckdb.connect(str(tmp_path / "lab.duckdb")) as db:
        assert db.sql("SELECT status, row_count FROM collection_runs ORDER BY attempt").fetchall() == [
            ("failed", 0), ("succeeded", 1),
        ]
        assert db.sql("SELECT count(*) FROM results").fetchone() == (1,)
    assert len(list((tmp_path / "raw" / "results").glob("*/*.parquet"))) == 3


@pytest.mark.parametrize("source, timestamp", [("", NOW), ("fixture", NOW.replace(tzinfo=None))])
def test_missing_provenance_is_rejected(tmp_path, monkeypatch, source, timestamp):
    monkeypatch.setitem(collection.COLLECTORS, "schedules", lambda _: [Records(source, timestamp, [game()])])
    assert not run(tmp_path, ["schedules"])
    assert not list((tmp_path / "raw").rglob("*.parquet"))


def test_weather_looks_up_only_open_games_and_preserves_response(tmp_path, monkeypatch):
    open_game = game(home_score="", away_score="")
    closed = game("closed", home_score="", away_score="", stadium_id="DAL00", roof="closed")
    uncertain = game("uncertain", home_score="", away_score="", stadium_id="DAL00", roof="")
    fixed = game("fixed", home_score="", away_score="", stadium_id="DET00", roof="dome")
    fixture_fetch = fixtures(tmp_path, [open_game, closed, uncertain, fixed])
    monkeypatch.setattr("nfl_lab.collectors.common.utc_now", lambda: NOW)
    monkeypatch.setattr(weather, "utc_now", lambda: NOW)
    forecast_calls = []
    response = {"hourly": {
        "time": ["2026-11-29T18:00"], "temperature_2m": [45], "wind_speed_10m": [10],
    }}

    def fetch(url, target):
        if url == SCHEDULE_URL:
            fixture_fetch(url, target)
        else:
            forecast_calls.append(urlparse(url).netloc)
            target.write_text(json.dumps(response), encoding="utf-8")

    batches = list(weather.collect(Context(tmp_path, 2026, 2026, True, fetch)))
    assert forecast_calls == ["api.open-meteo.com"]
    assert batches[1].rows[0]["game_id"] == open_game["game_id"]
    assert batches[1].rows[0]["source_record"] == response


def test_cli_reports_failure_and_writes_log(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(
        "start_season: 2026\nretry_backoff_seconds: 0\nweather_forecasts: false\n",
        encoding="utf-8",
    )

    def fail(_):
        raise OSError("test failure")

    monkeypatch.setitem(collection.COLLECTORS, "schedules", fail)
    assert main(["--root", str(tmp_path), "collect", "schedules", "--end-season", "2026"]) == 1
    assert (tmp_path / "logs" / "collection.log").is_file()


def test_service_retry_after_takes_precedence_over_backoff(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    calls = []

    def throttled(_):
        raise HTTPError(SCHEDULE_URL, 429, "rate limited", {"Retry-After": "60"}, None)

    monkeypatch.setitem(collection.COLLECTORS, "schedules", throttled)
    monkeypatch.setattr(collection, "sleep", calls.append)
    assert not run(tmp_path, ["schedules"])
    assert calls == [60, 60, 60]


def test_postgame_cutoff_and_game_personnel_changes(tmp_path):
    from nfl_lab.collection import rebuild_availability

    rows = [
        game("2023_08_BUF_NE", season="2023", week="8", gameday="2023-10-29",
             home_qb_id="qb1", home_qb_name="Starter One", home_coach="Coach One",
             away_qb_id="away", away_coach="Coach Away"),
        game("2023_09_BUF_NE", season="2023", week="9", gameday="2023-11-05",
             home_qb_id="qb2", home_qb_name="Starter Two", home_coach="Coach Two",
             away_qb_id="away", away_coach="Coach Away"),
        game("2023_10_BUF_NE", season="2023", week="10", gameday="2023-11-12",
             home_qb_id="qb3", home_coach="Coach Three", away_qb_id="away",
             away_coach="Coach Away", home_score="", away_score=""),
    ]
    fetch = fixtures(tmp_path, rows)
    data = tmp_path / "data"
    assert collection.collect(["schedules", "results", "coaches"], data,
                              start_season=2023, end_season=2023, backoff=0, fetch=fetch)
    rebuild_availability(data)
    with duckdb.connect(str(data / "lab.duckdb")) as db:
        week_nine_available = datetime(2023, 11, 5, 22, tzinfo=UTC)
        assert observations_before(db, "results", week_nine_available).project("game_id").fetchall() == [
            ("2023_08_BUF_NE",),
        ]
        freeze = datetime(2023, 11, 12, 17, 59, 59, tzinfo=UTC)
        assert set(observations_before(db, "schedules", freeze).project("game_id").fetchall()) == {
            ("2023_08_BUF_NE",), ("2023_09_BUF_NE",), ("2023_10_BUF_NE",),
        }
        assert db.sql("""
            SELECT change_type, previous_person, current_person, as_of
            FROM roster_changes ORDER BY change_type
        """).fetchall() == [
            ("head_coach", "Coach One", "Coach Two", week_nine_available),
            ("starting_qb", "qb1", "qb2", week_nine_available),
        ]


def test_week_and_report_dates_then_collection_fallback():
    from nfl_lab.storage.availability import refresh
    from nfl_lab.storage.store import initialize

    with duckdb.connect() as db:
        initialize(db)
        kickoff = datetime(2023, 11, 6, 1, tzinfo=UTC)
        report = datetime(2023, 11, 3, 18, tzinfo=UTC)
        db.execute("""
            INSERT INTO schedules (
                game_id, season, week, game_type, kickoff, home_team, run_id, source, collected_at, ingest_mode, as_of
            ) VALUES ('game', 2023, 9, 'REG', ?, 'BUF', 'run', 'fixture', ?, 'backfill', ?)
        """, [kickoff, NOW, NOW])
        db.execute("""
            INSERT INTO injuries (
                season, week, team, player_id, run_id, source, collected_at, published_at, ingest_mode, as_of
            ) VALUES (2023, 9, 'BUF', 'dated', 'run', 'fixture', ?, ?, 'backfill', ?),
                     (2023, 9, 'BUF', 'weekly', 'run', 'fixture', ?, NULL, 'backfill', ?),
                     (2023, 8, 'BUF', 'undated', 'run', 'fixture', ?, NULL, 'backfill', ?)
        """, [NOW, report, NOW, NOW, NOW, NOW, NOW])
        refresh(db)
        assert db.sql("SELECT player_id, as_of, as_of_method FROM injuries ORDER BY player_id").fetchall() == [
            ("dated", report, "report_date"),
            ("undated", NOW, "collection_time"),
            ("weekly", kickoff - timedelta(hours=24), "estimated"),
        ]


@pytest.mark.parametrize("live", [False, True])
def test_cli_requests_forecasts_only_for_live_collections(tmp_path, monkeypatch, live):
    from nfl_lab import cli

    (tmp_path / "config.yaml").write_text(
        "start_season: 2015\nretry_backoff_seconds: 0\nweather_forecasts: true\n",
        encoding="utf-8",
    )
    captured = {}
    monkeypatch.setattr(cli, "collect", lambda *args, **kwargs: captured.update(kwargs) or True)
    mode = "live" if live else "backfill"
    assert cli.main(["--root", str(tmp_path), "collect", "weather", "--ingest-mode", mode]) == 0
    assert captured["weather_forecasts"] is live
