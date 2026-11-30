"""Append inferred changes between consecutive complete team roster snapshots."""

SCHEMA = """season INTEGER NOT NULL, week INTEGER NOT NULL, team VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL, change_type VARCHAR NOT NULL,
    previous_status VARCHAR, current_status VARCHAR, previous_position VARCHAR, current_position VARCHAR"""

SQL = """
INSERT INTO roster_changes (
    season, week, team, player_id, change_type, previous_status, current_status,
    previous_position, current_position, run_id, source, collected_at, published_at, ingest_mode,
    as_of, as_of_method
)
WITH players AS (
    SELECT season, week, team, player_id, status, position,
        max(source) AS source, max(collected_at) AS collected_at, max(as_of) AS as_of
    FROM rosters
    WHERE run_id = $run_id AND player_id IS NOT NULL
    GROUP BY ALL
),
unique_players AS (
    SELECT * FROM players
    QUALIFY count(*) OVER (PARTITION BY season, week, team, player_id) = 1
),
weeks AS (
    SELECT season, week, team, max(source) AS source,
        max(collected_at) AS collected_at, max(as_of) AS as_of
    FROM rosters WHERE run_id = $run_id GROUP BY season, week, team
),
pairs AS (
    SELECT current.*, previous.collected_at AS previous_collected,
        previous.as_of AS previous_as_of
    FROM weeks current
    JOIN weeks previous ON previous.season = current.season
        AND previous.team = current.team AND previous.week = current.week - 1
),
before AS (
    SELECT p.season, p.week AS snapshot_week, p.team, p.player_id, p.status, p.position
    FROM unique_players p
),
changes AS (
    SELECT coalesce(current.season, previous.season) AS season,
        coalesce(current.team, previous.team) AS team,
        coalesce(current.snapshot_week, previous.snapshot_week + 1) AS week,
        coalesce(current.player_id, previous.player_id) AS player_id,
        CASE WHEN previous.player_id IS NULL THEN 'added'
             WHEN current.player_id IS NULL THEN 'removed'
             ELSE 'changed' END AS change_type,
        previous.status AS previous_status, current.status AS current_status,
        previous.position AS previous_position, current.position AS current_position
    FROM before current
    FULL JOIN before previous ON current.season = previous.season AND current.team = previous.team
        AND current.player_id = previous.player_id AND current.snapshot_week = previous.snapshot_week + 1
    WHERE current.player_id IS NULL OR previous.player_id IS NULL
        OR current.status IS DISTINCT FROM previous.status
        OR current.position IS DISTINCT FROM previous.position
)
SELECT c.season, c.week, c.team, player_id, change_type, previous_status, current_status,
    previous_position, current_position, $run_id, 'derived:weekly_rosters:' || p.source,
    greatest(p.previous_collected, p.collected_at), NULL, $ingest_mode,
    greatest(p.previous_as_of, p.as_of), 'parent_availability'
FROM changes c JOIN pairs p USING (season, week, team)
WHERE NOT EXISTS (
    SELECT 1 FROM rosters r
    WHERE r.run_id = $run_id AND r.season = c.season AND r.team = c.team AND r.player_id = c.player_id
      AND r.week IN (c.week, c.week - 1)
    GROUP BY r.week HAVING count(DISTINCT struct_pack(status := r.status, player_position := r.position)) > 1
)
"""


def derive(connection, run_id, ingest_mode):
    return connection.execute(SQL, {"run_id": run_id, "ingest_mode": ingest_mode}).fetchone()[0]
