from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from nfl_lab import collection, health
from nfl_lab.cli import main
from nfl_lab.collectors.common import Records
from nfl_lab.storage import store

FREEZE = datetime(2025, 10, 4, tzinfo=UTC)


@pytest.mark.parametrize("ingest_mode, eligible", [("backfill", 1), ("live", 0)])
def test_cutoff_uses_backfill_as_of_and_live_collection_time(tmp_path, monkeypatch, ingest_mode, eligible):
    historic = FREEZE - timedelta(seconds=1)
    fetched = FREEZE + timedelta(days=30)
    row = {"game_id": "2025_05_BUF_NE", "season": "2025", "home_score": "21", "away_score": "20"}

    def revisions(_):
        for publication in (historic, FREEZE, FREEZE + timedelta(seconds=1), None):
            yield Records("fixture", fetched, [row], publication)

    monkeypatch.setitem(collection.COLLECTORS, "results", revisions)
    assert collection.collect(["results"], tmp_path, start_season=2025, end_season=2025,
                              ingest_mode=ingest_mode, backoff=0)
    with duckdb.connect(str(tmp_path / "lab.duckdb")) as db:
        assert len(store.observations_before(db, "results", FREEZE).fetchall()) == eligible
        first = db.sql("""
            SELECT ingest_mode, as_of, collected_at FROM results ORDER BY published_at LIMIT 1
        """).fetchone()
    assert first == (ingest_mode, historic if eligible else fetched, fetched)


def test_legacy_schema_migration_preserves_collection_cutoff(tmp_path):
    db_path = tmp_path / "lab.duckdb"
    with duckdb.connect(str(db_path)) as db:
        db.execute("""
            CREATE TABLE results (game_id VARCHAR, season INTEGER, home_score INTEGER,
                away_score INTEGER, run_id VARCHAR, source VARCHAR, collected_at TIMESTAMPTZ, published_at TIMESTAMPTZ);
        """)
        db.execute("INSERT INTO results VALUES ('game', 2025, 21, 20, 'run', 'source', ?, NULL)", [FREEZE])
        store.initialize(db)
        store.initialize(db)
        assert db.sql("SELECT ingest_mode, as_of, collected_at FROM results").fetchone() == (
            "backfill", FREEZE, FREEZE,
        )
        assert not store.observations_before(db, "results", FREEZE).fetchall()


def test_roster_changes_are_derived_only_from_adjacent_team_snapshots(tmp_path, monkeypatch):
    def collect_fixture(context):
        target = context.work / "fixture.parquet"
        with duckdb.connect() as db:
            db.sql("""
                SELECT 2025 AS season, week, team, player_id AS gsis_id, NULL::VARCHAR AS espn_id,
                    NULL::VARCHAR AS sportradar_id, player_id AS full_name, 'REG' AS game_type,
                    'QB' AS position, status
                FROM (VALUES
                    (1, 'BUF', 'stable', 'ACT'), (2, 'BUF', 'stable', 'ACT'),
                    (1, 'BUF', 'changed', 'ACT'), (2, 'BUF', 'changed', 'RES'),
                    (1, 'BUF', 'removed', 'ACT'), (2, 'BUF', 'added', 'ACT'),
                    (4, 'BUF', 'gap', 'ACT'), (1, 'NE', 'first', 'ACT')
                ) AS rows(week, team, player_id, status)
            """).write_parquet(str(target))
        yield Records("fixture", FREEZE, target, season=2025)

    monkeypatch.setitem(collection.COLLECTORS, "rosters", collect_fixture)
    assert collection.collect(["rosters"], tmp_path, start_season=2025, end_season=2025, backoff=0)
    with duckdb.connect(str(tmp_path / "lab.duckdb")) as db:
        assert db.sql("""
            SELECT week, player_id, change_type, previous_status, current_status, as_of
            FROM roster_changes ORDER BY player_id
        """).fetchall() == [
            (2, "added", "added", None, "ACT", FREEZE),
            (2, "changed", "changed", "ACT", "RES", FREEZE),
            (2, "removed", "removed", "ACT", None, FREEZE),
        ]
        assert health.season_counts(db)["roster_changes"] == {2025: 3}


def test_source_gap_recorded_and_diagnostics_read_only(tmp_path, monkeypatch, capsys):
    def missing(_):
        yield Records("fixture", FREEZE, [], season=2025, gap="Source not available")

    monkeypatch.setitem(collection.COLLECTORS, "depth_charts", missing)
    assert not collection.collect(["depth_charts"], tmp_path / "data", start_season=2025,
                                  end_season=2025, backoff=0)
    (tmp_path / "config.yaml").write_text("start_season: 2025\n", encoding="utf-8")
    with duckdb.connect(str(tmp_path / "data" / "lab.duckdb")) as db:
        assert db.sql("SELECT status, ingest_mode FROM collection_runs").fetchone() == ("unavailable", "backfill")
        assert db.sql("SELECT season, as_of FROM collection_gaps").fetchone() == (2025, FREEZE)
    assert main(["--root", str(tmp_path), "status"]) == 0
    assert "unavailable" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "verify", "--end-season", "2025"]) == 1
    output = capsys.readouterr().out
    assert "Source not available" in output and "Verification FAILED" in output


def test_verify_detects_missing_raw_snapshot(tmp_path, monkeypatch, capsys):
    row = {"game_id": "2025_05_BUF_NE", "season": "2025", "home_score": "21", "away_score": "20"}
    monkeypatch.setitem(collection.COLLECTORS, "results", lambda _: [Records("fixture", FREEZE, [row])])
    assert collection.collect(["results"], tmp_path, start_season=2025, end_season=2025, backoff=0)
    with duckdb.connect(str(tmp_path / "lab.duckdb")) as db:
        assert health._verify_snapshots(db, tmp_path) == ([], 0)
        snapshot_dir = db.sql("SELECT snapshot_dir FROM collection_runs").fetchone()[0]
        (tmp_path / snapshot_dir).rename(tmp_path / "test-hidden-snapshot")
        assert not health.verify(db, tmp_path, 2025, 2025)
    assert "no raw files" in capsys.readouterr().out
