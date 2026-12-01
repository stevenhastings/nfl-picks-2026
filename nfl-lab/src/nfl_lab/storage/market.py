"""Separate closing market observations from schedule metadata."""

KICKOFF = """CASE WHEN nullif(payload->>'gametime','') IS NOT NULL THEN
    timezone('America/New_York', cast((payload->>'gameday') || ' ' || (payload->>'gametime') AS TIMESTAMP))
END"""

DDL = """
CREATE TABLE IF NOT EXISTS closing_lines (
    game_id VARCHAR NOT NULL, run_id VARCHAR NOT NULL,
    closing_spread DOUBLE, closing_total DOUBLE,
    closing_home_moneyline INTEGER, closing_away_moneyline INTEGER,
    source VARCHAR NOT NULL, collected_at TIMESTAMPTZ NOT NULL,
    published_at TIMESTAMPTZ, ingest_mode VARCHAR NOT NULL,
    as_of TIMESTAMPTZ NOT NULL, as_of_method VARCHAR NOT NULL,
    PRIMARY KEY (game_id, run_id)
);
CREATE TABLE IF NOT EXISTS closing_processed_runs (run_id VARCHAR PRIMARY KEY);
"""


def refresh(db, data_dir):
    runs = db.sql("""
        SELECT r.run_id, snapshot_dir, r.ingest_mode FROM collection_runs r
        WHERE collector='schedules' AND status IN ('succeeded','partial') AND snapshot_dir IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM closing_processed_runs m WHERE m.run_id=r.run_id)
        ORDER BY r.started_at,r.run_id
    """).fetchall()
    for run_id, directory, mode in runs:
        snapshots = sorted((data_dir / directory).glob("*.parquet"))
        if not snapshots:
            continue
        for snapshot in snapshots:
            db.execute("""
                UPDATE schedules s SET location=payload->>'location'
                FROM read_parquet(?) p WHERE p.run_id=s.run_id AND (payload->>'game_id')=s.game_id
                    AND s.location IS NULL AND payload->>'location' IS NOT NULL AND s.content_hash IS NULL
            """, [str(snapshot)])
            db.execute(f"""
                INSERT INTO closing_lines
                WITH fields AS (
                    SELECT payload->>'game_id' AS game_id, run_id, source, collected_at, {KICKOFF} AS kickoff,
                        try_cast(payload->>'spread_line' AS DOUBLE) AS spread,
                        try_cast(payload->>'total_line' AS DOUBLE) AS total,
                        try_cast(payload->>'home_moneyline' AS INTEGER) AS home_ml,
                        try_cast(payload->>'away_moneyline' AS INTEGER) AS away_ml
                    FROM read_parquet(?)
                ), latest AS (
                    SELECT c.* FROM closing_lines c SEMI JOIN fields f USING (game_id)
                    QUALIFY row_number() OVER (
                        PARTITION BY c.game_id ORDER BY c.collected_at DESC,c.run_id DESC
                    )=1
                )
                SELECT f.game_id,f.run_id,f.spread,f.total,f.home_ml,f.away_ml,
                    f.source,f.collected_at,NULL,?,f.kickoff,'kickoff'
                FROM fields f LEFT JOIN latest c USING (game_id)
                WHERE f.run_id=? AND f.kickoff <= f.collected_at
                  AND coalesce(f.spread,f.total,f.home_ml,f.away_ml) IS NOT NULL
                  AND (? <> 'live' OR row(f.kickoff,f.spread,f.total,f.home_ml,f.away_ml) IS DISTINCT FROM
                      row(c.as_of,c.closing_spread,c.closing_total,c.closing_home_moneyline,c.closing_away_moneyline))
                ON CONFLICT DO NOTHING
            """, [str(snapshot), mode, run_id, mode])
        db.execute("INSERT INTO closing_processed_runs VALUES (?)", [run_id])
