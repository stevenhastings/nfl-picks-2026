"""Read-only diagnostics for collection, provenance, coverage and raw storage."""

from pathlib import Path

from .collection_lock import pending_skips
from .storage.availability import METHODS
from .storage.store import CHANGE_ONLY, SCHEMAS, observations_before

SEASON_EXPR = {dataset: "season" for dataset in SCHEMAS}
SEASON_EXPR["weather"] = "try_cast(left(game_id, 4) AS INTEGER)"
SEASON_EXPR.pop("stadiums")
BOOKKEEPING = ("collection_runs", "collection_gaps")


def season_counts(db):
    """Count the newest observation batch for each dataset and season."""
    counts = {}
    for dataset, season_column in SEASON_EXPR.items():
        if dataset in CHANGE_ONLY:
            counts[dataset] = dict(db.sql(f"""
                SELECT d.season,count(DISTINCT d.game_id)
                FROM {dataset} d JOIN collection_runs r USING (run_id)
                WHERE r.status IN ('succeeded','partial') GROUP BY d.season
            """).fetchall())
            continue
        source = "rosters" if dataset == "roster_changes" else dataset
        counts[dataset] = dict(db.execute(f"""
            WITH batches AS (
                SELECT {season_column} AS season, d.run_id, count(*) AS n, r.started_at
                FROM {source} d JOIN collection_runs r USING (run_id)
                WHERE r.status IN ('succeeded', 'partial')
                GROUP BY ALL
            ), latest AS (
                SELECT season, run_id, n FROM batches
                QUALIFY row_number() OVER (PARTITION BY season ORDER BY started_at DESC, run_id DESC) = 1
            )
            {"SELECT season, n FROM latest" if dataset != "roster_changes" else
             "SELECT l.season, count(c.run_id) FROM latest l LEFT JOIN roster_changes c "
             "ON c.season=l.season AND (c.run_id=l.run_id OR c.change_type IN ('starting_qb','head_coach')) "
             "GROUP BY l.season"}
        """).fetchall())
    # The venue catalog is not seasonal. Attribute each mapped venue to its scheduled seasons.
    counts["stadiums"] = dict(db.sql("""
        SELECT s.season, count(DISTINCT s.stadium_id)
        FROM schedules s JOIN (SELECT DISTINCT stadium_id FROM stadiums) v USING (stadium_id)
        GROUP BY s.season
    """).fetchall())
    return counts


def _size(path):
    if path.is_file():
        return path.stat().st_size
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def lock_skips(db, data_dir):
    rows = {row[0]: row[1:] for row in db.sql("""
        SELECT run_id,collector,cast(ended_at AS VARCHAR),error
        FROM collection_runs WHERE status='skipped'
    """).fetchall()}
    for _, entry in pending_skips(data_dir):
        rows.setdefault(entry["run_id"], (entry["collector"],entry["ended_at"],entry["error"]))
    return list(rows.values())


def status(db, data_dir):
    print("NFL Lab collection status (UTC)")
    print(f"{'dataset':<15} {'latest attempt':<13} {'last successful collection':<29} {'stored rows':>12}  seasons")
    ranges = season_counts(db)
    for dataset in SCHEMAS:
        collector = "rosters" if dataset == "roster_changes" else dataset
        latest = db.execute("""
            SELECT status FROM collection_runs WHERE collector=?
            ORDER BY started_at DESC, run_id DESC LIMIT 1
        """, [collector]).fetchone()
        success = db.execute("""
            SELECT max(ended_at) FROM collection_runs
            WHERE collector=? AND status='succeeded'
        """, [collector]).fetchone()[0]
        count = db.sql(f"SELECT count(*) FROM {dataset}").fetchone()[0]
        seasons = sorted(ranges[dataset])
        span = f"{seasons[0]}–{seasons[-1]} ({len(seasons)})" if seasons else "—"
        last_success = success.isoformat(timespec="seconds") if success else "—"
        print(f"{dataset:<15} {latest[0] if latest else 'never':<13} {last_success:<29} {count:>12,}  {span}")

    failed = db.sql("SELECT count(*) FROM collection_runs WHERE status='failed'").fetchone()[0]
    incomplete = db.sql("SELECT count(*) FROM collection_runs WHERE status IN ('running','partial','unavailable')").fetchone()[0]
    gaps = db.sql("SELECT count(*) FROM collection_gaps").fetchone()[0]
    print(f"History: {failed} failed attempt(s), {incomplete} incomplete attempt(s), {gaps} recorded source gap(s)")
    skipped = lock_skips(db, data_dir)
    print(f"Lock contention: {len(skipped)} skipped operation(s)")
    for collector, ended, reason in sorted(skipped, key=lambda row: row[1])[-5:]:
        print(f"  {ended} {collector}: {reason}")
    print(f"DuckDB: {_size(data_dir / 'lab.duckdb'):,} bytes; raw: {_size(data_dir / 'raw'):,} bytes; logs: {_size(data_dir.parent / 'logs'):,} bytes")


def verify(db, data_dir, start_season, end_season):
    failures = 0
    warnings = 0

    def check(label, problem_count):
        nonlocal failures
        if problem_count:
            failures += 1
            print(f"FAIL {label}: {problem_count:,} issue(s)")
        else:
            print(f"PASS {label}")

    def warn(message):
        nonlocal warnings
        warnings += 1
        print(f"WARN {message}")

    print(f"NFL Lab verification ({start_season}–{end_season})")
    counts = season_counts(db)
    for dataset in SCHEMAS:
        missing = set(range(start_season, end_season + 1)) - {
            season for season, count in counts[dataset].items() if count > 0
        }
        check(f"{dataset}: season coverage" + (f" (missing {sorted(missing)})" if missing else ""), len(missing))
        check(f"{dataset}: provenance and cutoff", db.sql(f"""
            SELECT count(*) FROM {dataset}
            WHERE source IS NULL OR trim(source) = '' OR collected_at IS NULL
                OR as_of IS NULL OR ingest_mode IS NULL OR ingest_mode NOT IN ('live','backfill')
                OR (as_of > collected_at AND as_of_method <> 'live_result_embargo')
                OR (ingest_mode = 'live' AND as_of <> collected_at AND as_of_method <> 'live_result_embargo')
                OR (as_of_method='live_result_embargo' AND
                    (ingest_mode <> 'live' OR as_of <= collected_at OR '{dataset}' <> 'results'))
                OR as_of_method IS NULL OR as_of_method NOT IN {METHODS}
                OR (as_of_method IN ('collection_time','live_collection') AND as_of <> collected_at)
                OR (as_of_method IN ('source_publication','chart_timestamp','report_date')
                    AND (published_at IS NULL OR published_at <> as_of))
                OR (published_at IS NOT NULL AND published_at > collected_at)
        """).fetchone()[0])
        parent = (
            "CASE d.change_type WHEN 'starting_qb' THEN 'schedules' WHEN 'head_coach' THEN 'coaches' ELSE 'rosters' END"
            if dataset == "roster_changes" else f"'{dataset}'"
        )
        check(f"{dataset}: collection lineage", db.sql(f"""
            SELECT count(*) FROM {dataset} d LEFT JOIN collection_runs r USING (run_id)
            WHERE r.run_id IS NULL OR r.collector <> ({parent}) OR r.status NOT IN ('succeeded', 'partial')
                OR r.ingest_mode IS DISTINCT FROM d.ingest_mode
        """).fetchone()[0])

    check("collection bookkeeping provenance", sum(db.sql(f"""
        SELECT count(*) FROM {table}
        WHERE as_of IS NULL OR ingest_mode IS NULL OR ingest_mode NOT IN ('live','backfill')
    """).fetchone()[0] for table in BOOKKEEPING))
    check("nonnegative final scores", db.sql("""
        SELECT count(*) FROM results WHERE home_score < 0 OR away_score < 0
    """).fetchone()[0])
    check("stadium coordinate bounds and roof classifications", db.sql("""
        SELECT count(*) FROM stadiums WHERE latitude NOT BETWEEN -90 AND 90
           OR longitude NOT BETWEEN -180 AND 180 OR roof_type NOT IN ('fixed', 'retractable', 'outdoor')
           OR is_dome IS DISTINCT FROM (roof_type = 'fixed')
    """).fetchone()[0])
    check("scheduled venues mapped", db.sql("""
        SELECT count(DISTINCT s.stadium_id) FROM schedules s
        ANTI JOIN stadiums v USING (stadium_id)
    """).fetchone()[0])
    check("roster change types and adjacent week lineage", db.sql("""
        SELECT count(*) FROM roster_changes c
        WHERE c.change_type NOT IN ('added','removed','changed','starting_qb','head_coach')
        OR (c.change_type IN ('added','removed','changed') AND (
            NOT EXISTS (SELECT 1 FROM rosters r WHERE r.run_id=c.run_id
              AND r.season=c.season AND r.team=c.team AND r.week=c.week)
            OR NOT EXISTS (SELECT 1 FROM rosters r WHERE r.run_id=c.run_id
              AND r.season=c.season AND r.team=c.team AND r.week=c.week-1)
        ))
        OR (c.change_type IN ('starting_qb','head_coach') AND (
            c.game_id IS NULL OR c.previous_person IS NULL OR c.current_person IS NULL
            OR c.previous_person=c.current_person
        ))
    """).fetchone()[0])
    for dataset in ("results", "play_by_play", "team_stats", "player_stats", "coaches", "weather"):
        unmatched = db.sql(f"""
            SELECT count(DISTINCT d.game_id) FROM {dataset} d ANTI JOIN schedules s USING (game_id)
        """).fetchone()[0]
        if unmatched:
            warn(f"{dataset}: {unmatched:,} distinct game IDs absent from collected schedules")
        else:
            check(f"{dataset}: game IDs match collected schedules", 0)

    for dataset in ("play_by_play", "team_stats", "player_stats"):
        check(f"{dataset}: collected final games covered", db.execute(f"""
            SELECT count(DISTINCT r.game_id) FROM results r ANTI JOIN {dataset} d USING (game_id)
            WHERE r.season BETWEEN ? AND ?
        """, [start_season, end_season]).fetchone()[0])
    check("coaches: home and away assignments for collected final games", db.execute("""
        WITH expected AS (
            SELECT DISTINCT s.game_id, s.home_team AS team, 'home' AS side
            FROM schedules s SEMI JOIN results r USING (game_id) WHERE s.season BETWEEN $start AND $end
            UNION
            SELECT DISTINCT s.game_id, s.away_team AS team, 'away' AS side
            FROM schedules s SEMI JOIN results r USING (game_id) WHERE s.season BETWEEN $start AND $end
        )
        SELECT count(*) FROM expected ANTI JOIN coaches USING (game_id, team, side)
    """, {"start": start_season, "end": end_season}).fetchone()[0])
    for dataset in ("player_stats", "rosters"):
        unidentified = db.execute(f"""
            SELECT count(*) FROM {dataset} WHERE player_id IS NULL AND season BETWEEN ? AND ?
        """, [start_season, end_season]).fetchone()[0]
        if unidentified:
            warn(f"{dataset}: {unidentified:,} source rows without a stable player ID")

    check("closing market is separate and timestamped at kickoff", db.sql("""
        SELECT count(*) FROM closing_lines c LEFT JOIN collection_runs r USING (run_id)
        WHERE r.collector IS DISTINCT FROM 'schedules' OR r.status NOT IN ('succeeded','partial')
          OR c.as_of > c.collected_at OR c.as_of_method <> 'kickoff'
          OR NOT EXISTS (SELECT 1 FROM schedules s WHERE s.game_id=c.game_id AND s.kickoff=c.as_of)
    """).fetchone()[0])

    skipped = lock_skips(db, data_dir)
    if skipped:
        warn(f"{len(skipped)} operation(s) skipped due to lock contention; see nfl-lab status")
    raw_problems, legacy = _verify_snapshots(db, data_dir)
    check("raw Parquet integrity and clean row counts", len(raw_problems))
    for problem in raw_problems:
        print(f"  {problem}")
    if legacy:
        warn(f"{legacy} immutable Milestone 1A Parquet files retain legacy capture metadata; DuckDB applies current availability rules")
    for collector, season, reason in db.execute("""
        SELECT g.collector, g.season, g.reason
        FROM collection_gaps g JOIN collection_runs r USING (run_id)
        WHERE g.season BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM collection_runs newer
              WHERE newer.collector=g.collector AND newer.started_at > r.started_at
                AND newer.status='succeeded' AND g.season BETWEEN newer.start_season AND newer.end_season
          )
        QUALIFY row_number() OVER (PARTITION BY g.collector, g.season ORDER BY r.started_at DESC) = 1
    """, [start_season, end_season]).fetchall():
        warn(f"{collector} {season}: {reason}")
    print(f"Verification {'FAILED' if failures else 'PASSED'} ({failures} failed checks, {warnings} warnings)")
    return not failures


def _verify_snapshots(db, data_dir: Path):
    problems = []
    legacy = 0
    # Read-only diagnostics also support databases predating the separate raw count.
    columns = {row[0] for row in db.sql("DESCRIBE collection_runs").fetchall()}
    logged_raw = "coalesce(raw_row_count,row_count)" if "raw_row_count" in columns else "row_count"
    runs = db.sql(f"""
        SELECT run_id, collector, row_count, snapshot_dir, start_season, ingest_mode, {logged_raw}
        FROM collection_runs WHERE status IN ('succeeded','partial')
    """).fetchall()
    for run_id, collector, expected_count, directory, start_season, mode, expected_raw in runs:
        snapshots = sorted((data_dir / directory).glob("*.parquet")) if directory else []
        if not snapshots:
            problems.append(f"{collector}/{run_id}: no raw files")
            continue
        try:
            raw_count = 0
            for snapshot in snapshots:
                raw = db.read_parquet(str(snapshot))
                condition = "source IS NULL OR trim(source) = '' OR collected_at IS NULL OR run_id IS NULL OR run_id <> ?"
                params = [run_id]
                if {"ingest_mode", "as_of"} <= set(raw.columns):
                    condition += """ OR ingest_mode IS NULL OR ingest_mode <> ?
                        OR as_of IS NULL OR as_of > collected_at
                        OR (ingest_mode='live' AND as_of <> collected_at)
                        OR (as_of < collected_at AND published_at IS DISTINCT FROM as_of)
                        OR (published_at IS NOT NULL AND published_at > collected_at)"""
                    params.append(mode)
                elif start_season is None:
                    legacy += 1
                else:
                    problems.append(f"{snapshot.name} ({run_id}): missing raw provenance columns")
                quoted_query = f"""
                    SELECT count(*), count(*) FILTER (WHERE {condition}) FROM read_parquet(?)
                """
                n_rows, invalid = db.execute(quoted_query, [*params, str(snapshot)]).fetchone()
                raw_count += n_rows
                if invalid:
                    problems.append(f"{snapshot.name} ({run_id}): {invalid} invalid provenance rows")
            clean_count = db.execute(f"SELECT count(*) FROM {collector} WHERE run_id=?", [run_id]).fetchone()[0]
            change_only = collector in CHANGE_ONLY and mode == "live"
            if (raw_count != expected_raw or clean_count != expected_count or clean_count > raw_count
                    or (not change_only and clean_count != raw_count)):
                problems.append(f"{collector}/{run_id}: raw={raw_count}/{expected_raw}, "
                                f"clean={clean_count}/{expected_count} (actual/logged)")
        except Exception as error:
            problems.append(f"{collector}/{run_id}: {error}")
    return problems, legacy


def verify_freeze(db, season, week):
    """Compare eligible game IDs with the schedule up to the preceding week."""
    from datetime import timedelta

    kickoff = db.execute("""
        SELECT min(kickoff) FROM schedules WHERE season=? AND week=? AND game_type='REG'
    """, [season, week]).fetchone()[0]
    if kickoff is None:
        print(f"No regular-season kickoff for {season} Week {week}")
        return False
    frozen_at = kickoff - timedelta(seconds=1)
    expected_rows = db.execute("""
        SELECT DISTINCT game_id, season FROM schedules
        WHERE kickoff IS NOT NULL AND (season < ? OR (season=? AND week<? AND game_type='REG'))
    """, [season, season, week]).fetchall()
    expected = {game_id for game_id, _ in expected_rows}
    current_season = {game_id for game_id, year in expected_rows if year == season}
    print(f"Freeze: {frozen_at.isoformat()} (before {season} Week {week})")
    print(f"Expected: {len(expected):,} historical games, including {len(current_season):,} in {season}")
    passed = True
    matchups = {row[0] for row in db.execute("""
        SELECT DISTINCT game_id FROM schedules WHERE season=? AND week=? AND game_type='REG'
    """, [season, week]).fetchall()}
    for table in ("schedules", "results", "play_by_play", "team_stats", "player_stats"):
        eligible = {
            row[0] for row in observations_before(db, table, frozen_at).project("game_id").distinct().fetchall()
        }
        target = expected | matchups if table == "schedules" else expected
        missing, later = target - eligible, eligible - target
        print(f"{table}: {len(eligible):,} visible, {len(eligible & current_season):,} prior games in {season}, "
              f"{len(missing):,} missing, {len(later):,} unexpected")
        if table == "schedules":
            print(f"Week {week} matchups visible: {len(eligible & matchups)}/{len(matchups)}")
        passed &= not (missing or later)
    close_ids = {row[0] for row in observations_before(db, "closing_lines", frozen_at)
                 .project("game_id").distinct().fetchall()}
    premature = close_ids & matchups
    print(f"Week {week} closing lines visible before kickoff: {len(premature)}")
    return passed and not premature
