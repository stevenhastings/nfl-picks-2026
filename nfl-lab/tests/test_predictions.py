import csv
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from nfl_lab import collection, grading, hypotheses, predict
from nfl_lab.collectors.common import Records
from nfl_lab.export import write_log
from nfl_lab.storage.store import observations_before

KICKOFF = datetime(2023, 11, 12, 18, tzinfo=UTC)
FREEZE = KICKOFF - timedelta(hours=2)
GAME_ID = "2023_10_BUF_NE"
SKILL = Path(__file__).resolve().parents[1] / "skill"


def fixture_game(**overrides):
    return {
        "game_id": GAME_ID, "season": "2023", "week": "10", "game_type": "REG",
        "gameday": "2023-11-12", "gametime": "13:00", "home_team": "NE", "away_team": "BUF",
        "stadium_id": "BOS00", "stadium": "Gillette Stadium", "roof": "outdoors",
        "location": "Home", "home_score": "", "away_score": "", "spread_line": "3",
        "total_line": "44", "home_moneyline": "-135", "away_moneyline": "120", **overrides,
    }


def collect(project, names, monkeypatch, captured, row):
    def observations(_):
        yield Records("fixture", captured, [row])

    for name in names:
        monkeypatch.setitem(collection.COLLECTORS, name, observations)
    monkeypatch.setattr(grading, "utc_now", lambda: captured)
    assert collection.collect(names, project / "data", start_season=2023, end_season=2023,
                              ingest_mode="live", backoff=0)


def test_frozen_predictions_survive_postkickoff_writes_and_autograde(tmp_path, monkeypatch):
    collect(tmp_path, ["schedules"], monkeypatch, FREEZE-timedelta(days=2), fixture_game())
    database = tmp_path / "data" / "lab.duckdb"
    with duckdb.connect(str(database)) as db:
        assert db.sql("SELECT count(*) FROM closing_lines").fetchone() == (0,)
        quote = predict.add_quote(
            db, game_id=GAME_ID, quoted_at=FREEZE-timedelta(minutes=10),
            now=FREEZE-timedelta(minutes=9), source="fixture book", spread=1, total=43,
            home_moneyline=-120, away_moneyline=110,
        )
        predict.add_quote(db, game_id=GAME_ID, quoted_at=FREEZE, now=FREEZE, source="same instant", spread=50)
        assert predict.freeze(db, season=2023, week=10, due=True, now=FREEZE)["official"] == 2
        frozen = db.sql("""
            SELECT prediction_id, model_id, home_win_probability, inputs_hash, market_quote_id
            FROM predictions WHERE official_slot=1 ORDER BY model_id
        """).fetchall()
        assert all(row[4] == quote and len(row[3]) == 64 for row in frozen)
        assert predict.freeze(db, season=2023, week=10, now=FREEZE+timedelta(seconds=1))["official"] == 0
        assert predict.freeze(db, season=2023, week=10, now=KICKOFF)["late"] == 2
        assert db.sql("""
            SELECT prediction_id, model_id, home_win_probability, inputs_hash, market_quote_id
            FROM predictions WHERE official_slot=1 ORDER BY model_id
        """).fetchall() == frozen
        assert db.sql("SELECT count(*) FROM predictions WHERE is_late AND official_slot IS NULL").fetchone() == (2,)
        with pytest.raises(duckdb.ConstraintException):
            db.execute("""
                INSERT INTO predictions SELECT 'duplicate', * EXCLUDE (prediction_id)
                FROM predictions WHERE official_slot=1 LIMIT 1
            """)

    collect(tmp_path, ["results"], monkeypatch, KICKOFF+timedelta(hours=3),
            fixture_game(home_score="28", away_score="14"))
    with duckdb.connect(str(database)) as db:
        assert db.sql("SELECT count(*) FROM prediction_grades").fetchone() == (0,)
        assert not observations_before(db, "results", KICKOFF+timedelta(hours=4)).fetchall()

    collect(tmp_path, ["schedules"], monkeypatch, KICKOFF+timedelta(hours=5),
            fixture_game(home_score="28", away_score="14"))
    with duckdb.connect(str(database)) as db:
        assert db.sql("""
            SELECT g.ats, g.totals, g.spread_clv, g.total_clv
            FROM prediction_grades g JOIN predictions p USING (prediction_id) WHERE p.model_id='elo'
        """).fetchone() == ("win", "loss", 2.0, 1.0)
        assert grading.grade(db, now=KICKOFF+timedelta(hours=6)) == 0
        assert db.sql("SELECT count(*) FROM prediction_grades").fetchone() == (2,)
        report = tmp_path / "reports" / "2023" / "week_10.md"
        assert "Matched closing market" in report.read_text(encoding="utf-8")
        with pytest.raises(ValueError, match="template is missing"):
            write_log(db, tmp_path)
        template = tmp_path / "template.csv"
        template.write_text("week,game,home_win_prob,model,brier\n", encoding="utf-8")
        exported = write_log(db, tmp_path, template=template)
        with exported.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        assert rows[0] == ["week", "game", "home_win_prob", "model", "brier"]
        assert len(rows) == 3 and {row[3] for row in rows[1:]} == {"elo", "market"}
        skill_template = SKILL / "templates" / "predictions_log.csv"
        skill_export = write_log(db, tmp_path, template=skill_template, output=tmp_path / "skill-export.csv")
        script = SKILL / "scripts" / "lab.py"
        environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        grade_output = subprocess.check_output(
            [sys.executable, str(script), "grade", str(skill_export)], encoding="utf-8", env=environment,
        )
        calibration = subprocess.check_output(
            [sys.executable, str(script), "calibrate", str(skill_export), "--exclude-late"],
            encoding="utf-8", env=environment,
        )
        assert "Graded 1 of 1 rows" in grade_output
        assert "Market " in calibration and "Market nan" not in calibration
        assert "## Calibration" in calibration
        with skill_export.open(encoding="utf-8", newline="") as stream:
            skill_rows = list(csv.DictReader(stream))
        assert len(skill_rows) == 1
        skill_row = skill_rows[0]
        assert list(skill_row) == skill_template.read_text(encoding="utf-8").strip().split(",")
        assert skill_row["our_pick"] == "NE"
        assert skill_row["our_spread_call"] == "NE -1"
        assert skill_row["closing_spread_home"] == "-3.0"
        assert (skill_row["ats_result"], skill_row["total_result"], skill_row["beat_closing_line"]) == (
            "W", "L", "1",
        )


    collect(tmp_path, ["schedules", "results"], monkeypatch, KICKOFF+timedelta(hours=6),
            fixture_game(home_score="28", away_score="14"))
    with duckdb.connect(str(database)) as db:
        assert db.sql("SELECT count(*) FROM prediction_grades").fetchone() == (2,)


def test_live_market_keeps_closing_quotes_out_of_pregame_inputs(tmp_path, monkeypatch):
    collect(tmp_path, ["schedules"], monkeypatch, FREEZE-timedelta(days=1), fixture_game())
    with duckdb.connect(str(tmp_path / "data" / "lab.duckdb")) as db:
        result = predict.freeze(db, season=2023, week=10, now=FREEZE)
        assert result == {"official": 1, "late": 0, "without_market": 1, "games": 1}
        assert db.sql("SELECT model_id, freeze_spread, market_quote_id FROM predictions").fetchone() == (
            "elo", None, None,
        )

def test_hypothesis_seed_replaces_provisional_definitions_and_preserves_canonical_status():
    ledger = SKILL / "templates" / "knowledge_ledger.md"
    with duckdb.connect() as db:
        assert hypotheses.seed(db, ledger) == ("H-01", "H-02", "H-03")
        db.execute("""
            UPDATE hypotheses SET statement='Provisional', seed_source='working descriptions',
                status='rejected', evidence='Old provisional result' WHERE hypothesis_id='H-03'
        """)
        db.execute("UPDATE hypotheses SET status='rejected' WHERE hypothesis_id='H-01'")
        hypotheses.seed(db, ledger)
        assert db.sql("""
            SELECT hypothesis_id, status, evidence FROM hypotheses ORDER BY hypothesis_id
        """).fetchall() == [("H-01", "rejected", None), ("H-02", "testing", None), ("H-03", "testing", None)]
        assert "wind" in db.sql("SELECT statement FROM hypotheses WHERE hypothesis_id='H-03'").fetchone()[0]


def test_live_settlement_keeps_raw_polls_and_only_appends_changed_clean_content(tmp_path, monkeypatch):
    from nfl_lab.health import _verify_snapshots, season_counts

    initial = fixture_game(home_score="28", away_score="14")
    polls = [
        initial, dict(initial), {**initial, "spread_line": "4"},
        {**initial, "gametime": "13:05", "home_score": "31", "spread_line": "4"},
        initial,
    ]
    for index, game in enumerate(polls):
        captured = KICKOFF + timedelta(hours=5, minutes=index * 30)
        collect(tmp_path, ["schedules", "results"], monkeypatch, captured, game)

    data = tmp_path / "data"
    with duckdb.connect(str(data / "lab.duckdb")) as db:
        for dataset in ("schedules", "results"):
            assert db.execute("""
                SELECT row_count,raw_row_count FROM collection_runs WHERE collector=?
                ORDER BY started_at
            """, [dataset]).fetchall() == [(1, 1), (0, 1), (0, 1), (1, 1), (1, 1)]
            hashes = db.sql(f"SELECT content_hash FROM {dataset} ORDER BY collected_at").fetchall()
            assert len(hashes) == 3 and hashes[0] == hashes[2] != hashes[1]
            assert len(list((data / "raw" / dataset).glob("*/*.parquet"))) == len(polls)
        assert db.sql("SELECT closing_spread FROM closing_lines ORDER BY collected_at").fetchall() == [
            (3,), (4,), (4,), (3,),
        ]
        assert season_counts(db)["schedules"] == {2023: 1}
        assert season_counts(db)["results"] == {2023: 1}
        assert _verify_snapshots(db, data) == ([], 0)


def test_lock_contention_waits_and_persists_skip_for_diagnostics(tmp_path, monkeypatch, capsys):
    from time import monotonic

    from filelock import FileLock, Timeout

    from nfl_lab import collection_lock, health

    captured = KICKOFF - timedelta(days=1)
    collect(tmp_path, ["schedules"], monkeypatch, captured, fixture_game())
    data = tmp_path / "data"
    monkeypatch.setattr(collection_lock, "WAIT_SECONDS", 0.1)
    with FileLock(str(data / ".collection.lock")):
        start = monotonic()
        with pytest.raises(Timeout):
            collect(tmp_path, ["schedules"], monkeypatch, captured, fixture_game())
        assert monotonic() - start >= 0.1
        with duckdb.connect(str(data / "lab.duckdb"), read_only=True) as db:
            health.status(db, data)
            assert "1 skipped operation" in capsys.readouterr().out
            health.verify(db, data, 2023, 2023)
            assert "skipped due to lock contention" in capsys.readouterr().out
    collect(tmp_path, ["schedules"], monkeypatch, captured, fixture_game())
    with duckdb.connect(str(data / "lab.duckdb"), read_only=True) as db:
        assert db.sql("SELECT collector,row_count FROM collection_runs WHERE status='skipped'").fetchall() == [
            ("schedules", 0),
        ]
        assert len(health.lock_skips(db, data)) == 1
    assert not list(collection_lock.pending_skips(data))
