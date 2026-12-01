"""Append-only observation storage, with separate bookkeeping for collection attempts."""

import json
from pathlib import Path

import duckdb

from nfl_lab.collectors.common import Records
from nfl_lab.prediction_store import initialize as initialize_predictions

from . import market, roster_changes, seasonal

CHANGE_ONLY = {"schedules", "results"}
METADATA = "run_id, source, collected_at, published_at, ingest_mode, as_of"
SCHEMAS = {
    "schedules": """game_id VARCHAR NOT NULL, season INTEGER NOT NULL, week INTEGER NOT NULL,
        game_type VARCHAR, kickoff TIMESTAMPTZ, home_team VARCHAR, away_team VARCHAR,
        stadium_id VARCHAR, roof VARCHAR, location VARCHAR""",
    "results": """game_id VARCHAR NOT NULL, season INTEGER NOT NULL,
        home_score INTEGER NOT NULL, away_score INTEGER NOT NULL""",
    "play_by_play": """game_id VARCHAR NOT NULL, play_id BIGINT NOT NULL, season INTEGER NOT NULL,
        week INTEGER, play_type VARCHAR, posteam VARCHAR, defteam VARCHAR, epa DOUBLE,
        yards_gained DOUBLE, description VARCHAR, raw_snapshot VARCHAR NOT NULL""",
    "stadiums": """stadium_id VARCHAR NOT NULL, stadium VARCHAR, latitude DOUBLE NOT NULL,
        longitude DOUBLE NOT NULL, roof_type VARCHAR NOT NULL, is_dome BOOLEAN NOT NULL""",
    "coaches": """season INTEGER NOT NULL, week INTEGER NOT NULL, game_id VARCHAR NOT NULL,
        team VARCHAR NOT NULL, side VARCHAR NOT NULL, coach VARCHAR NOT NULL""",
    "weather": """game_id VARCHAR NOT NULL, weather_at TIMESTAMPTZ,
        temperature_f DOUBLE, wind_mph DOUBLE, kind VARCHAR NOT NULL""",
}
SCHEMAS.update(seasonal.SCHEMAS)
SCHEMAS["roster_changes"] = roster_changes.SCHEMA

GAME_ID = "nullif(payload->>'game_id', '')"
SEASON = "cast(payload->>'season' AS INTEGER)"
PROJECTIONS = {
    "schedules": f"""{GAME_ID}, {SEASON}, cast(payload->>'week' AS INTEGER), payload->>'game_type',
        {market.KICKOFF},
        payload->>'home_team', payload->>'away_team',
        CASE WHEN lower(payload->>'stadium') LIKE '%tottenham%' THEN 'LON02'
             ELSE nullif(payload->>'stadium_id', '') END,
        nullif(payload->>'roof', ''), nullif(payload->>'location', '')""",
    "results": f"""{GAME_ID}, {SEASON}, cast(payload->>'home_score' AS INTEGER),
        cast(payload->>'away_score' AS INTEGER)""",
    "play_by_play": """game_id, play_id, season, week, play_type, posteam, defteam,
        epa, yards_gained, "desc", ?""",
    "stadiums": """payload->>'stadium_id', payload->>'stadium',
        cast(payload->>'latitude' AS DOUBLE), cast(payload->>'longitude' AS DOUBLE),
        payload->>'roof_type', payload->>'roof_type' = 'fixed'""",
    "coaches": """cast(payload->'game'->>'season' AS INTEGER),
        cast(payload->'game'->>'week' AS INTEGER), payload->'game'->>'game_id',
        CASE WHEN (payload->>'side') = 'home' THEN payload->'game'->>'home_team'
             ELSE payload->'game'->>'away_team' END,
        payload->>'side',
        CASE WHEN (payload->>'side') = 'home' THEN payload->'game'->>'home_coach'
             ELSE payload->'game'->>'away_coach' END""",
    "weather": f"""{GAME_ID}, cast(payload->>'weather_at' AS TIMESTAMPTZ),
        cast(nullif(payload->>'temperature_f', '') AS DOUBLE),
        cast(nullif(payload->>'wind_mph', '') AS DOUBLE), payload->>'kind'""",
}


def initialize(connection):
    initialize_predictions(connection)
    connection.execute(market.DDL)
    connection.execute("SET TimeZone = 'UTC'")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS collection_runs (
            run_id VARCHAR PRIMARY KEY, collector VARCHAR NOT NULL,
            attempt INTEGER NOT NULL, started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ, status VARCHAR NOT NULL,
            row_count BIGINT NOT NULL, error VARCHAR, snapshot_dir VARCHAR,
            ingest_mode VARCHAR NOT NULL, as_of TIMESTAMPTZ NOT NULL,
            start_season INTEGER, end_season INTEGER
        )
    """)
    for name, schema in SCHEMAS.items():
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS {name} (
                {schema}, run_id VARCHAR NOT NULL, source VARCHAR NOT NULL,
                collected_at TIMESTAMPTZ NOT NULL, published_at TIMESTAMPTZ,
                ingest_mode VARCHAR NOT NULL CHECK (ingest_mode IN ('live', 'backfill')),
                as_of TIMESTAMPTZ NOT NULL
            )
        """)


    connection.execute("ALTER TABLE schedules ADD COLUMN IF NOT EXISTS location VARCHAR")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS collection_gaps (
            run_id VARCHAR NOT NULL, collector VARCHAR NOT NULL, season INTEGER NOT NULL,
            source VARCHAR NOT NULL, collected_at TIMESTAMPTZ NOT NULL, published_at TIMESTAMPTZ,
            reason VARCHAR NOT NULL, ingest_mode VARCHAR NOT NULL, as_of TIMESTAMPTZ NOT NULL
        )
    """)
    if any(row[0] == "player_id" and row[2] == "NO"
           for row in connection.execute("DESCRIBE player_stats").fetchall()):
        connection.execute("ALTER TABLE player_stats ALTER COLUMN player_id DROP NOT NULL")
    _migrate_provenance(connection, "collection_runs", "started_at")
    for column in ("start_season", "end_season"):
        connection.execute(f"ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS {column} INTEGER")
    connection.execute("ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS raw_row_count BIGINT")
    for table in sorted(CHANGE_ONLY):
        connection.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS content_hash VARCHAR")
    for dataset in SCHEMAS:
        _migrate_provenance(connection, dataset, "collected_at")

    for table in (*SCHEMAS, "collection_runs", "collection_gaps"):
        connection.execute(f"""
            ALTER TABLE {table} ADD COLUMN IF NOT EXISTS as_of_method VARCHAR DEFAULT 'collection_time'
        """)
    for column in ("game_id", "previous_person", "current_person", "previous_person_name", "current_person_name"):
        connection.execute(f"ALTER TABLE roster_changes ADD COLUMN IF NOT EXISTS {column} VARCHAR")


def _migrate_provenance(connection, table, timestamp):
    # Legacy rows have no documented publication cutoff. Preserve their prior eligibility.
    columns = {row[0] for row in connection.execute(f"DESCRIBE {table}").fetchall()}
    if {"ingest_mode", "as_of"} <= columns:
        return
    connection.begin()
    try:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN ingest_mode VARCHAR DEFAULT 'backfill'")
        connection.execute(f"ALTER TABLE {table} ADD COLUMN as_of TIMESTAMPTZ")
        connection.execute(f"UPDATE {table} SET as_of = {timestamp}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _validate_timestamp(value):
    if value is None or value.utcoffset() is None:
        raise ValueError("Provenance timestamps must be timezone-aware")


def write_snapshot(connection, batch: Records, run_id: str, destination: Path,
                   collector: str, ingest_mode: str):
    if not batch.source.strip():
        raise ValueError("Observation source is required")
    _validate_timestamp(batch.collected_at)
    if batch.published_at is not None:
        _validate_timestamp(batch.published_at)
    metadata = [run_id, batch.source, batch.collected_at, batch.published_at, ingest_mode, batch.season]
    stamp = """?::VARCHAR AS run_id, ?::VARCHAR AS source,
        ?::TIMESTAMPTZ AS collected_at, ?::TIMESTAMPTZ AS batch_published_at,
        ?::VARCHAR AS ingest_mode, ?::INTEGER AS source_season"""
    if isinstance(batch.rows, Path):
        source = connection.read_parquet(str(batch.rows))
        column = seasonal.publication_column(collector, source.columns)
        source_rows = "SELECT * FROM read_parquet(?)"
        params = [str(batch.rows)]
        publication = f"try_cast({column} AS TIMESTAMPTZ)" if column else "batch_published_at"
        chart_time = ", published_at AS chart_at" if column == "dt" else ""
    else:
        payloads = [json.dumps(row, default=lambda value: value.isoformat()) for row in batch.rows]
        source_rows = "SELECT payload::JSON AS payload FROM unnest(?::VARCHAR[]) AS rows(payload)"
        params = [payloads]
        publication = "batch_published_at"
        chart_time = ""

    connection.sql(f"""
        WITH source_rows AS ({source_rows}),
        stamped AS (
            SELECT *, {stamp} FROM source_rows
        ), published AS (
            SELECT * EXCLUDE (batch_published_at), {publication} AS published_at FROM stamped
        )
        SELECT *,
            CASE WHEN ingest_mode = 'backfill' AND published_at <= collected_at
                 THEN published_at ELSE collected_at END AS as_of
            {chart_time}
        FROM published
    """, params=[*params, *metadata]).write_parquet(str(destination), compression="zstd")


def load_snapshots(connection, collector, snapshots, data_dir):
    count = raw_count = 0
    fields = [field.strip().split()[0] for field in SCHEMAS[collector].split(",")]
    field_list = ", ".join(fields)
    columns = f"{field_list}, {METADATA}, as_of_method"
    for snapshot in snapshots:
        raw_count += connection.execute("SELECT count(*) FROM read_parquet(?)", [str(snapshot)]).fetchone()[0]
        params = [str(snapshot)]
        if collector == "play_by_play":
            params.insert(0, snapshot.relative_to(data_dir).as_posix())
        if collector in seasonal.SCHEMAS:
            snapshot_columns = connection.read_parquet(str(snapshot)).columns
            projection = seasonal.projection(collector, snapshot_columns)
        else:
            projection = PROJECTIONS[collector]
        projected = f"""
            SELECT {projection}, {METADATA},
                CASE WHEN ingest_mode='live' THEN 'live_collection'
                     WHEN as_of < collected_at THEN 'source_publication' ELSE 'collection_time' END
            FROM read_parquet(?)
        """
        if collector not in CHANGE_ONLY:
            count += connection.execute(f"INSERT INTO {collector} ({columns}) {projected}", params).fetchone()[0]
            continue

        # Hash normalized clean content, keeping run metadata and raw-only fields out.
        previous_fields = ", ".join(f"s.{field}" for field in fields)
        count += connection.execute(f"""
            INSERT INTO {collector} ({columns}, content_hash)
            WITH projected({columns}) AS ({projected}),
            incoming AS (
                SELECT *, sha256(to_json(row({field_list}))) AS content_hash FROM projected
                QUALIFY ingest_mode <> 'live' OR row_number() OVER (PARTITION BY game_id,content_hash ORDER BY collected_at DESC)=1
            ), latest AS (
                SELECT s.game_id,coalesce(s.content_hash,sha256(to_json(row({previous_fields})))) AS content_hash
                FROM {collector} s SEMI JOIN incoming i USING (game_id)
                QUALIFY row_number() OVER (PARTITION BY s.game_id ORDER BY s.collected_at DESC,s.run_id DESC)=1
            )
            SELECT i.* FROM incoming i LEFT JOIN latest l USING (game_id)
            WHERE i.ingest_mode <> 'live' OR i.content_hash IS DISTINCT FROM l.content_hash
        """, params).fetchone()[0]
    return count, raw_count


def observations_before(connection, collector, frozen_at):
    """Return the eligible pool. Callers still select revisions and event-time features."""
    if collector not in SCHEMAS and collector != "closing_lines":
        raise ValueError(f"Unknown collector: {collector}")
    _validate_timestamp(frozen_at)
    return connection.sql(f"""
        SELECT * FROM {collector}
        WHERE CASE WHEN ingest_mode = 'backfill' THEN as_of ELSE greatest(as_of, collected_at) END < ?
          AND (published_at IS NULL OR published_at < ?)
    """, params=[frozen_at, frozen_at])
