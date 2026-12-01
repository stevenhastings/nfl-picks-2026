"""Derive actual starting-QB and head-coach changes from game assignments."""

def refresh(db, data_dir):
    db.execute("""
        CREATE OR REPLACE TEMP TABLE qb_assignments (
            game_id VARCHAR, team VARCHAR, person VARCHAR, display_name VARCHAR, run_id VARCHAR,
            source VARCHAR, collected_at TIMESTAMPTZ, published_at TIMESTAMPTZ
        )
    """)
    raw_runs = db.sql("""
        SELECT snapshot_dir FROM collection_runs
        WHERE collector='schedules' AND status IN ('succeeded','partial') AND snapshot_dir IS NOT NULL
    """).fetchall()
    for directory, in raw_runs:
        for snapshot in sorted((data_dir / directory).glob("*.parquet")):
            published = "published_at" if "published_at" in db.read_parquet(str(snapshot)).columns else "NULL"
            db.execute(f"""
                INSERT INTO qb_assignments
                SELECT payload->>'game_id', payload->>'home_team', nullif(payload->>'home_qb_id',''),
                    nullif(payload->>'home_qb_name',''), run_id, source, collected_at, {published} FROM read_parquet(?)
                UNION ALL
                SELECT payload->>'game_id', payload->>'away_team', nullif(payload->>'away_qb_id',''),
                    nullif(payload->>'away_qb_name',''), run_id, source, collected_at, {published} FROM read_parquet(?)
            """, [str(snapshot), str(snapshot)])
    db.execute("""
        INSERT INTO roster_changes (
            season, week, team, player_id, change_type, run_id, source, collected_at, published_at,
            ingest_mode, as_of, as_of_method, game_id, previous_person, current_person,
            previous_person_name, current_person_name
        )
        WITH assignments AS (
            SELECT q.game_id, q.team, q.person, q.display_name, q.run_id, q.source,
                q.collected_at, q.published_at, r.ingest_mode,
                CASE WHEN r.ingest_mode='backfill' AND g.complete_at <= q.collected_at
                     THEN g.complete_at ELSE q.collected_at END AS as_of, 'starting_qb' AS kind
            FROM qb_assignments q JOIN collection_runs r USING (run_id) JOIN availability_games g USING (game_id)
            UNION ALL
            SELECT game_id, team, nullif(trim(coach),''), nullif(trim(coach),''), run_id, source,
                collected_at, published_at, ingest_mode, as_of, 'head_coach'
            FROM coaches
        ), latest AS (
            SELECT * FROM assignments
            QUALIFY row_number() OVER (PARTITION BY game_id, team, kind ORDER BY collected_at DESC, run_id DESC) = 1
        ), slots AS (
            SELECT game_id, season, week, kickoff, home_team AS team FROM availability_games WHERE has_final
            UNION ALL
            SELECT game_id, season, week, kickoff, away_team FROM availability_games WHERE has_final
        ), ordered AS (
            SELECT s.*, kinds.kind, a.person, a.display_name, a.run_id, a.source, a.collected_at,
                a.published_at, a.ingest_mode, a.as_of,
                lag(a.person) OVER chronology AS previous_person,
                lag(a.display_name) OVER chronology AS previous_name,
                lag(a.collected_at) OVER chronology AS previous_collected,
                lag(coalesce(greatest(a.as_of, a.published_at), a.as_of)) OVER chronology AS previous_available
            FROM slots s CROSS JOIN (VALUES ('starting_qb'), ('head_coach')) kinds(kind)
            LEFT JOIN latest a USING (game_id, team, kind)
            WINDOW chronology AS (
                PARTITION BY CASE s.team WHEN 'OAK' THEN 'LV' WHEN 'SD' THEN 'LAC'
                    WHEN 'STL' THEN 'LA' ELSE s.team END, kinds.kind
                ORDER BY s.kickoff, s.game_id
            )
        )
        SELECT season, week, team, CASE WHEN kind='starting_qb' THEN person ELSE 'coach:' || person END,
            kind, run_id, 'derived:' || kind || ':' || source, greatest(collected_at,previous_collected),
            published_at, ingest_mode,
            CASE WHEN ingest_mode='live' THEN greatest(collected_at,previous_collected)
                 ELSE greatest(as_of,published_at,previous_available) END,
            'parent_availability', game_id, previous_person, person, previous_name, display_name
        FROM ordered o
        WHERE previous_person <> person
          AND NOT EXISTS (
            SELECT 1 FROM roster_changes r WHERE r.game_id=o.game_id AND r.team=o.team
                AND r.change_type=o.kind AND r.previous_person=o.previous_person AND r.current_person=o.person
          )
    """)
