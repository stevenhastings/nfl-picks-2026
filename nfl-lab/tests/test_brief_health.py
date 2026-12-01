from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from nfl_lab import brief, jobs, operations
from nfl_lab.collection import COLLECTORS
from nfl_lab.collectors import odds
from nfl_lab.collectors.common import Records
from nfl_lab.predict import add_quote
from nfl_lab.storage.store import initialize, write_snapshot

NOW = datetime(2026, 12, 1, 16, tzinfo=UTC)
GAME = "2026_13_BUF_NE"
PRIOR = "2026_12_BUF_NE"


def test_brief_uses_available_inputs_and_labels_qb_change(tmp_path):
    data = tmp_path / "data"
    raw = data / "raw" / "schedules" / "r"
    raw.mkdir(parents=True)
    earlier = NOW - timedelta(days=2)
    future = NOW + timedelta(seconds=1)
    kickoff = NOW + timedelta(days=1)
    previous = kickoff - timedelta(days=7)
    with duckdb.connect(str(data / "lab.duckdb")) as writer:
        initialize(writer)
        writer.execute("""
            INSERT INTO schedules (game_id,season,week,home_team,away_team,stadium_id,roof,kickoff,
                run_id,source,collected_at,ingest_mode,as_of)
            VALUES (?,2026,13,'NE','BUF','BOS00','outdoors',?,'r','schedule',?,'live',?),
                   (?,2026,12,'NE','BUF','BOS00','outdoors',?,'r','schedule',?,'live',?)
        """, [GAME, kickoff, earlier, earlier, PRIOR, previous, earlier, earlier])
        writer.execute("""
            INSERT INTO results (game_id,season,home_score,away_score,run_id,source,collected_at,ingest_mode,as_of)
            VALUES (?,2026,24,21,'r','scores',?,'live',?)
        """, [PRIOR, earlier, earlier])
        writer.execute("""
            INSERT INTO collection_runs (run_id,collector,attempt,started_at,status,row_count,snapshot_dir,
                ingest_mode,as_of) VALUES ('r','schedules',1,?,'succeeded',1,'raw/schedules/r','live',?)
        """, [earlier, earlier])
        write_snapshot(writer, Records("schedule", earlier, [{
            "game_id": PRIOR, "home_qb_id": "old", "home_qb_name": "Old Starter",
            "gameday": "2026-11-25", "gametime": "11:00",
        }]), "r", raw/"prior.parquet", "schedules", "live")
        writer.execute("""
            INSERT INTO stadiums (stadium_id,stadium,latitude,longitude,roof_type,is_dome,run_id,source,
                collected_at,ingest_mode,as_of)
            VALUES ('BOS00','Gillette Stadium',42,-71,'outdoor',false,'r','venue',?,'live',?)
        """, [earlier, earlier])
        add_quote(writer, game_id=GAME, quoted_at=earlier, now=earlier, source="fixture book",
                  spread=2.5, total=45, home_moneyline=-150, away_moneyline=130)
        add_quote(writer, game_id=GAME, quoted_at=future, now=future, source="future book", spread=99)
        for available, new_qb, status, epa, temperature in [
            (earlier, "New Starter", "Questionable", 0.4, 39),
            (NOW, "Future Starter", "Out", 99, 99),
        ]:
            writer.execute("""
                INSERT INTO depth_charts (season,week,team,player_id,player_name,position,depth_rank,
                    run_id,source,collected_at,ingest_mode,as_of)
                VALUES (2026,13,'NE','new',?,'QB',1,'r','depth',?,'live',?)
            """, [new_qb, available, available])
            writer.execute("""
                INSERT INTO injuries (season,week,team,position,player_name,report_status,run_id,source,
                    collected_at,ingest_mode,as_of)
                VALUES (2026,13,'NE','WR','Receiver',?,'r','injury feed',?,'live',?)
            """, [status, available, available])
            writer.execute("""
                INSERT INTO play_by_play (game_id,play_id,season,play_type,posteam,defteam,epa,
                    raw_snapshot,run_id,source,collected_at,ingest_mode,as_of)
                VALUES (?,1,2026,'pass','NE','BUF',?,'prior.parquet','r','plays',?,'live',?)
            """, [PRIOR, epa, available, available])
            writer.execute("""
                INSERT INTO weather (game_id,weather_at,temperature_f,wind_mph,kind,run_id,source,
                    collected_at,ingest_mode,as_of)
                VALUES (?,?,?,12,'forecast','r','forecast feed',?,'live',?)
            """, [GAME, kickoff, temperature, available, available])

    with duckdb.connect(str(data / "lab.duckdb"), read_only=True) as reader:
        reader.execute("SET TimeZone='UTC'")
        brief.write(reader, data, 2026, 13, now=NOW)
    document = (tmp_path / "reports" / "briefs" / "2026_week_13.md").read_text(encoding="utf-8")
    for item in ("## BUF @ NE", "Gillette Stadium", "home win 58.0%", "Captured 2026-11-29",
                 "New Starter", "Old Starter", "Possible QB change", "Questionable",
                 "+0.400 EPA/play", "7.0 days between kickoffs", "39 °F, wind 12 mph"):
        assert item in document
    assert all(item not in document for item in ("future book", "Future Starter", "· Out ·", "99 °F", "+99.000"))


@pytest.mark.parametrize("broken", [False, True])
def test_health_reports_schedule_quota_freshness_and_missed_pulls(tmp_path, monkeypatch, capsys, broken):
    data = tmp_path / "data"
    data.mkdir()
    heartbeats = []
    for job, (cadence, _) in jobs.CADENCE.items():
        for elapsed in range(30, 25 * 3600, cadence):
            start = NOW - timedelta(seconds=elapsed)
            if broken and job == "odds" and elapsed == 90:
                continue
            heartbeats.append({"job": job, "started_at": start,
                               "ended_at": start+timedelta(seconds=1), "exit_code": 0})
    monkeypatch.setattr(jobs, "recent", lambda *_: iter(heartbeats))
    with duckdb.connect() as db:
        initialize(db)
        db.execute(odds.SCHEMA)
        start = NOW - timedelta(minutes=10)
        for name in COLLECTORS:
            db.execute("""
                INSERT INTO collection_runs (run_id,collector,attempt,started_at,ended_at,status,row_count,
                    ingest_mode,as_of) VALUES (?,?,1,?,?,'succeeded',0,'live',?)
            """, [name, name, start, start, start])
        db.execute("""
            INSERT INTO odds_requests (request_id,started_at,ended_at,purpose,status,credits,provider_remaining)
            VALUES ('odds',?,?,'routine',?,3,?)
        """, [start, start, "failed" if broken else "success", 0 if broken else 447])
        if broken:
            db.execute("""
                INSERT INTO collection_runs (run_id,collector,attempt,started_at,ended_at,status,row_count,
                    ingest_mode,as_of) VALUES ('skip','schedules',0,?,?,'skipped',0,'live',?)
            """, [start,start,start])
            db.execute("""
                INSERT INTO schedules (game_id,season,week,kickoff,run_id,source,collected_at,ingest_mode,as_of)
                VALUES (?,2026,13,?,'r','test',?,'live',?)
            """, [GAME, NOW-timedelta(hours=1), NOW-timedelta(days=1), NOW-timedelta(days=1)])
        assert operations.report(db, data, {}, now=NOW) is (not broken)
    output = capsys.readouterr().out
    if broken:
        for item in ("odds: PROBLEM", "Missed final odds pulls: 1", "1 failed provider request",
                     "schedules: 1 skipped", "budget is insufficient"):
            assert item in output
    else:
        assert "Missed final odds pulls: 0" in output
        assert "3/450" in output and "PROBLEM" not in output


def test_job_journal_records_start_before_dispatch_and_keeps_exit_code(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "utc_now", lambda: NOW)

    def dispatch(argv):
        assert argv[-2:] == ["collect", "odds"]
        entry, = jobs.recent(tmp_path, NOW)
        assert entry["ended_at"] is None
        return 7

    assert jobs.run(tmp_path, "odds", dispatch) == 7
    entry, = jobs.recent(tmp_path, NOW)
    assert entry["exit_code"] == 7 and entry["ended_at"] == NOW
