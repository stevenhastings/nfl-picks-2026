"""Recalculate clean availability from source dates without rewriting raw snapshots."""

GAME_TABLES = (
    "results", "play_by_play", "team_stats", "player_stats", "coaches", "weather",
)
WEEK_TABLES = ("rosters", "depth_charts", "injuries")
METHODS = (
    "collection_time", "live_collection", "kickoff_plus_4h", "week_date",
    "report_date", "chart_timestamp", "source_publication", "parent_availability", "week_start", "estimated", "live_result_embargo",
)


def _dated(value, method, fallback="collected_at", fallback_method="'collection_time'"):
    valid = f"({value}) <= collected_at"
    return (
        f"CASE WHEN {valid} THEN {value} ELSE {fallback} END",
        f"CASE WHEN {valid} THEN '{method}' ELSE {fallback_method} END",
    )


def _update(db, table, value, method, join="", predicate="TRUE"):
    db.execute(f"""
        UPDATE {table} AS target SET as_of = candidate.available, as_of_method = candidate.method
        FROM (
            SELECT target.rowid AS id, {value} AS available, {method} AS method
            FROM {table} target {join}
            WHERE target.ingest_mode='backfill' AND ({predicate})
        ) candidate
        WHERE target.rowid = candidate.id
          AND (target.as_of IS DISTINCT FROM candidate.available
              OR target.as_of_method IS DISTINCT FROM candidate.method)
    """)


def _refs(db):
    db.execute("""
        CREATE OR REPLACE TEMP TABLE availability_games AS
        WITH latest AS (
            SELECT game_id, season, week, game_type, kickoff, home_team, away_team
            FROM schedules WHERE kickoff IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC, run_id DESC) = 1
        )
        SELECT latest.*, kickoff + INTERVAL '4 hours' AS complete_at,
            EXISTS (SELECT 1 FROM results r WHERE r.game_id = latest.game_id) AS has_final
        FROM latest
    """)
    db.execute("""
        CREATE OR REPLACE TEMP TABLE availability_weeks AS
        SELECT season, week, max(complete_at) AS week_date,
            timezone('America/New_York',
                date_trunc('week', timezone('America/New_York', min(kickoff)))) AS week_start
        FROM availability_games GROUP BY season, week
    """)


def refresh(db):
    _refs(db)
    fallback, fallback_method = _dated("target.published_at", "source_publication")
    _update(db, "schedules", *_dated("w.week_start", "week_start", fallback, fallback_method), """
        LEFT JOIN availability_weeks w ON target.season=w.season AND target.week=w.week
    """)
    db.execute("""
        CREATE OR REPLACE TEMP TABLE injury_games AS
        SELECT season, week, team, min(kickoff) - INTERVAL '24 hours' AS estimate
        FROM (
            SELECT season, week, home_team AS team, kickoff FROM availability_games
            UNION ALL
            SELECT season, week, away_team, kickoff FROM availability_games
        ) GROUP BY season, week, team
    """)
    for table in GAME_TABLES:
        safeguard = {
            "coaches": "AND g.has_final",
            "weather": "AND target.kind='observed'",
        }.get(table, "")
        fallback, fallback_method = _dated("target.published_at", "source_publication")
        _update(db, table, *_dated("g.complete_at", "kickoff_plus_4h", fallback, fallback_method),
                f"LEFT JOIN availability_games g ON target.game_id=g.game_id {safeguard}")

    db.execute("""
        UPDATE results AS r
        SET as_of=greatest(r.collected_at, g.complete_at),
            as_of_method=CASE WHEN g.complete_at > r.collected_at THEN 'live_result_embargo'
                              ELSE 'live_collection' END
        FROM availability_games g
        WHERE g.game_id=r.game_id AND r.ingest_mode='live'
          AND r.as_of IS DISTINCT FROM greatest(r.collected_at, g.complete_at)
    """)

    for table in WEEK_TABLES:
        week = "w.week_date"
        join = "LEFT JOIN availability_weeks w ON target.season=w.season AND target.week=w.week"
        if table == "depth_charts":
            # The undated Super Bowl bye has an identifiable calendar week.
            week = "coalesce(w.week_date, bye.week_date)"
            join += """
                LEFT JOIN (
                    SELECT season, max(complete_at) + INTERVAL '7 days' AS week_date
                    FROM availability_games WHERE game_type='CON' GROUP BY season
                ) bye ON target.season=bye.season AND target.game_type='SBBYE'
            """
        value, method = _dated(week, "week_date")
        if table == "injuries":
            join += """
                LEFT JOIN injury_games i ON target.season=i.season AND target.week=i.week
                    AND (CASE target.team WHEN 'JAC' THEN 'JAX' WHEN 'WSH' THEN 'WAS' ELSE target.team END)=i.team
            """
            estimate, estimate_method = _dated("i.estimate", "estimated")
            value, method = _dated("target.published_at", "report_date", estimate, estimate_method)
        if table == "depth_charts":
            # The newer format supplies chart timestamps instead of week labels.
            value, method = _dated("target.chart_at", "chart_timestamp", value, method)
        _update(db, table, value, method, join)

    db.execute("""
        WITH weeks AS (
            SELECT run_id, season, week, team, max(as_of) AS available
            FROM rosters GROUP BY ALL
        )
        UPDATE roster_changes AS c
        SET as_of=greatest(previous.available, current.available), as_of_method='parent_availability'
        FROM weeks current JOIN weeks previous
            ON previous.run_id=current.run_id AND previous.season=current.season
            AND previous.team=current.team AND previous.week=current.week-1
        WHERE c.run_id=current.run_id AND c.season=current.season
            AND c.team=current.team AND c.week=current.week
            AND c.change_type IN ('added','removed','changed')
            AND (c.as_of IS DISTINCT FROM greatest(previous.available, current.available)
                 OR c.as_of_method <> 'parent_availability')
    """)
