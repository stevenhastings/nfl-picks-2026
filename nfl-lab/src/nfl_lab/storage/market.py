"""Separate closing market observations from schedule metadata."""

DDL = """
CREATE TABLE IF NOT EXISTS closing_lines (
    game_id VARCHAR NOT NULL, run_id VARCHAR NOT NULL,
    closing_spread DOUBLE, closing_total DOUBLE,
    closing_home_moneyline INTEGER, closing_away_moneyline INTEGER,
    source VARCHAR NOT NULL, collected_at TIMESTAMPTZ NOT NULL,
    published_at TIMESTAMPTZ, ingest_mode VARCHAR NOT NULL,
    as_of TIMESTAMPTZ NOT NULL, as_of_method VARCHAR NOT NULL,
    PRIMARY KEY (game_id, run_id)
)
"""


def refresh(db, data_dir):
    runs = db.sql("""
        SELECT run_id, snapshot_dir FROM collection_runs r
        WHERE collector='schedules' AND status IN ('succeeded','partial') AND snapshot_dir IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM closing_lines m WHERE m.run_id=r.run_id)
    """).fetchall()
    for run_id, directory in runs:
        for snapshot in sorted((data_dir / directory).glob("*.parquet")):
            db.execute("""
                UPDATE schedules s SET location=payload->>'location'
                FROM read_parquet(?) p WHERE p.run_id=s.run_id AND (payload->>'game_id')=s.game_id
                    AND s.location IS NULL
            """, [str(snapshot)])
            db.execute("""
                INSERT INTO closing_lines
                WITH fields AS (
                    SELECT payload->>'game_id' AS game_id, run_id,
                        try_cast(payload->>'spread_line' AS DOUBLE) AS spread,
                        try_cast(payload->>'total_line' AS DOUBLE) AS total,
                        try_cast(payload->>'home_moneyline' AS INTEGER) AS home_moneyline,
                        try_cast(payload->>'away_moneyline' AS INTEGER) AS away_moneyline
                    FROM read_parquet(?)
                )
                SELECT f.game_id, f.run_id, spread, total, f.home_moneyline, f.away_moneyline,
                    s.source, s.collected_at, NULL, s.ingest_mode, s.kickoff, 'kickoff'
                FROM fields f JOIN schedules s USING (game_id,run_id)
                WHERE f.run_id=? AND s.kickoff <= s.collected_at
                  AND coalesce(spread, total, f.home_moneyline, f.away_moneyline) IS NOT NULL
                ON CONFLICT DO NOTHING
            """, [str(snapshot), run_id])
