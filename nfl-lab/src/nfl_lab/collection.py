"""Collection orchestration and retries."""

import logging
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import HTTPError
from uuid import uuid4

import duckdb

from .collection_lock import flush_skips, writer_lock
from .collectors import (
    coaches, depth_charts, injuries, play_by_play, player_stats, results, rosters,
    schedules, stadiums, team_stats, weather,
)
from .collectors.common import Context, utc_now
from .grading import grade, write_weekly_reports
from .storage import availability, market, personnel
from .storage.roster_changes import derive
from .storage.store import initialize, load_snapshots, write_snapshot

COLLECTORS = {
    "schedules": schedules.collect,
    "results": results.collect,
    "stadiums": stadiums.collect,
    "weather": weather.collect,
    "play_by_play": play_by_play.collect,
    "team_stats": team_stats.collect,
    "player_stats": player_stats.collect,
    "injuries": injuries.collect,
    "rosters": rosters.collect,
    "depth_charts": depth_charts.collect,
    "coaches": coaches.collect,
}
LOGGER = logging.getLogger(__name__)
MAX_RETRIES = 3


def _retry_delay(error, delay, now):
    if not isinstance(error, HTTPError) or error.headers is None:
        return delay
    retry_after = error.headers.get("Retry-After")
    if not retry_after:
        return delay
    try:
        advised = int(retry_after)
    except ValueError:
        try:
            advised = (parsedate_to_datetime(retry_after) - now).total_seconds()
        except (TypeError, ValueError):
            return delay
    return max(delay, advised)


def _collect_one(connection, data_dir, name, context_options, backoff, ingest_mode):
    raw_dir = data_dir / "raw" / name
    raw_dir.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, MAX_RETRIES + 2):
        run_id = uuid4().hex
        started = utc_now()
        destination = raw_dir / run_id
        connection.execute("""
            INSERT INTO collection_runs (run_id, collector, attempt, started_at, status, row_count,
                ingest_mode, as_of, start_season, end_season, as_of_method)
            VALUES (?, ?, ?, ?, 'running', 0, ?, ?, ?, ?, ?)
        """, [run_id, name, attempt, started, ingest_mode, started,
              context_options["start_season"], context_options["end_season"],
              "live_collection" if ingest_mode == "live" else "collection_time"])
        try:
            with TemporaryDirectory(prefix=".collect-", dir=raw_dir) as temp:
                work = Path(temp)
                snapshots = []
                gaps = []
                for index, batch in enumerate(COLLECTORS[name](Context(work, **context_options))):
                    if batch.gap or (batch.season is not None and not batch.rows):
                        gaps.append(batch)
                        continue
                    filename = f"{index:03d}.parquet"
                    staged = work / filename
                    write_snapshot(connection, batch, run_id, staged, name, ingest_mode)
                    destination.mkdir(exist_ok=True)
                    snapshot = destination / filename
                    staged.rename(snapshot)
                    snapshots.append(snapshot)
                    if isinstance(batch.rows, Path):
                        batch.rows.unlink()
                if not snapshots and not gaps:
                    raise ValueError(f"{name} emitted no snapshots")

            with _transaction(connection):
                count, raw_count = load_snapshots(connection, name, snapshots, data_dir)
                if name == "rosters":
                    changes = derive(connection, run_id, ingest_mode)
                    LOGGER.info("derived %s roster changes", changes)
                for gap in gaps:
                    connection.execute("""
                        INSERT INTO collection_gaps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, [run_id, name, gap.season, gap.source, gap.collected_at, gap.published_at,
                          gap.gap or "Source returned no rows", ingest_mode, gap.collected_at,
                          "live_collection" if ingest_mode == "live" else "collection_time"])
                status = ("partial" if snapshots else "unavailable") if gaps else "succeeded"
                snapshot_dir = destination.relative_to(data_dir).as_posix() if snapshots else None
                connection.execute("""
                    UPDATE collection_runs SET status=?, ended_at=?, row_count=?, raw_row_count=?,
                        snapshot_dir=? WHERE run_id=?
                """, [status, utc_now(), count, raw_count, snapshot_dir, run_id])
            LOGGER.info("%s %s on attempt %s (%s clean rows, %s raw rows, %s source gaps)",
                        name, status, attempt, count, raw_count, len(gaps))
            return not gaps
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            LOGGER.error("%s attempt %s/%s failed: %s", name, attempt, MAX_RETRIES + 1, message)
            snapshot_dir = destination.relative_to(data_dir).as_posix() if destination.is_dir() else None
            connection.execute("""
                UPDATE collection_runs SET status='failed', ended_at=?, error=?,
                    snapshot_dir=? WHERE run_id=?
            """, [utc_now(), message, snapshot_dir, run_id])
            if attempt <= MAX_RETRIES:
                sleep(_retry_delay(error, backoff * 2 ** (attempt - 1), utc_now()))
    return False


@contextmanager
def _transaction(connection):
    connection.begin()
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def collect(names, data_dir, *, backoff, ingest_mode="backfill", **context_options):
    if ingest_mode not in {"backfill", "live"}:
        raise ValueError(f"Unknown ingest mode: {ingest_mode}")
    data_dir.mkdir(parents=True, exist_ok=True)
    with writer_lock(data_dir, names, ingest_mode):
        with duckdb.connect(str(data_dir / "lab.duckdb")) as connection:
            initialize(connection)
            flush_skips(connection, data_dir)
            # The lock guarantees that an earlier running attempt has stopped.
            connection.execute("""
                UPDATE collection_runs SET status='failed', ended_at=?,
                    error='Process interrupted before completion'
                WHERE status='running'
            """, [utc_now()])
            results = [
                _collect_one(connection, data_dir, name, context_options, backoff, ingest_mode)
                for name in names
            ]
            with _transaction(connection):
                availability.refresh(connection)
                market.refresh(connection, data_dir)
                personnel.refresh(connection, data_dir)
            _remove_schedule_market_columns(connection)
            if set(names).intersection({"schedules", "results"}):
                with _transaction(connection):
                    graded = grade(connection)
                if graded:
                    write_weekly_reports(connection, data_dir.parent)
                    LOGGER.info("graded %s frozen predictions", graded)
    return all(results)


def rebuild_availability(data_dir):
    """Apply current rules to existing observations and derive personnel changes."""
    database = data_dir / "lab.duckdb"
    if not database.is_file():
        raise ValueError("no lab database found; run nfl-lab collect first")
    with writer_lock(data_dir, ["rebuild-availability"]):
        with duckdb.connect(str(database)) as connection:
            initialize(connection)
            flush_skips(connection, data_dir)
            with _transaction(connection):
                availability.refresh(connection)
                market.refresh(connection, data_dir)
                personnel.refresh(connection, data_dir)
            _remove_schedule_market_columns(connection)


def _remove_schedule_market_columns(connection):
    """Retire duplicate clean columns after the source snapshots have been split."""
    columns = {row[0] for row in connection.sql("DESCRIBE schedules").fetchall()}
    legacy = columns.intersection({"spread_line", "total_line", "home_moneyline", "away_moneyline"})
    if not legacy:
        return
    with _transaction(connection):
        for column in sorted(legacy):
            connection.execute(f"ALTER TABLE schedules DROP COLUMN {column}")
