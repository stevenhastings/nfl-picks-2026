"""Short, read-only operational report over scheduler and collector telemetry."""

from datetime import datetime, timedelta

from . import jobs
from .collection import COLLECTORS
from .collection_lock import pending_skips
from .collectors.common import utc_now
from .collectors.odds import Settings


def _table(db, name):
    return db.execute("""
        SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name=?
    """, [name]).fetchone()[0] > 0


def _job_status(project, now, since):
    records = list(jobs.recent(project, now))
    problems = False
    for job, (cadence, grace) in jobs.CADENCE.items():
        history = sorted((row for row in records if row["job"] == job and row["started_at"] <= now),
                         key=lambda row: row["started_at"])
        recent = [row for row in history if row["started_at"] >= since
                  or (row["ended_at"] is not None and row["ended_at"] >= since)]
        prior = [row["started_at"] for row in history if row["started_at"] < since]
        times = [prior[-1] if prior else since, *[row["started_at"] for row in recent
                                                 if row["started_at"] >= since], now]
        gaps = sum((b - a).total_seconds() > cadence + grace for a, b in zip(times, times[1:]))
        unfinished = [row for row in recent if row["ended_at"] is None]
        max_runtime = timedelta(hours=4) if job == "collection" else timedelta(minutes=20)
        failures = sum(row.get("exit_code", 0) != 0 for row in recent)
        failures += sum(now - row["started_at"] > max_runtime for row in unfinished)
        problem = not recent or gaps or failures
        problems |= bool(problem)
        print(f"  {job}: {'PROBLEM' if problem else 'OK'} · {len(recent)} run(s), "
              f"{gaps} late gap(s), {failures} failure(s), {len(unfinished)} unfinished")
    return problems


def report(db, data_dir, settings, *, now=None):
    now = now or utc_now()
    since = now - timedelta(hours=24)
    print(f"NFL Lab health · last 24 hours through {now:%Y-%m-%d %H:%M:%S} UTC")
    print("Scheduled jobs (recorded invocations)")
    issues = _job_status(data_dir.parent, now, since)

    failures = db.execute("""
        SELECT collector,status,count(*) FROM collection_runs
        WHERE coalesce(ended_at,started_at) BETWEEN ? AND ? AND status IN ('failed','skipped','partial','unavailable')
        GROUP BY ALL ORDER BY collector,status
    """, [since, now]).fetchall()
    pending = [entry for _, entry in pending_skips(data_dir) if since <= datetime.fromisoformat(entry["ended_at"]) <= now
               and not db.execute("SELECT 1 FROM collection_runs WHERE run_id=?", [entry["run_id"]]).fetchone()]
    print("Collection problems")
    if not failures and not pending:
        print("  None")
    for name, state, count in failures:
        print(f"  {name}: {count} {state}")
    for entry in pending:
        print(f"  {entry['collector']}: lock skip pending import")
    issues |= bool(failures or pending)

    final_filter = (
        "AND NOT EXISTS (SELECT 1 FROM odds_final_windows f WHERE f.kickoff=s.kickoff)"
        if _table(db, "odds_final_windows") else ""
    )
    missed = db.execute(f"""
        WITH latest AS (
            SELECT game_id,kickoff FROM schedules WHERE as_of <= $now
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        )
        SELECT s.kickoff,string_agg(s.game_id, ', ' ORDER BY s.game_id)
        FROM latest s WHERE s.kickoff BETWEEN $since AND $now {final_filter}
          AND EXISTS (SELECT 1 FROM schedules known WHERE known.game_id=s.game_id AND known.kickoff=s.kickoff
              AND known.as_of < s.kickoff AND (known.published_at IS NULL OR known.published_at < s.kickoff))
        GROUP BY s.kickoff ORDER BY s.kickoff
    """, {"since": since, "now": now}).fetchall()
    print(f"Missed final odds pulls: {len(missed)}")
    for kickoff, games in missed:
        print(f"  {kickoff:%Y-%m-%d %H:%M} UTC · {games}")
    issues |= bool(missed)

    settings = Settings(**settings)
    used = routine = today = failed_odds = 0
    remaining = last_api_pull = None
    if _table(db, "odds_requests"):
        used, routine, today, failed_odds = db.execute("""
            SELECT coalesce(sum(credits),0),coalesce(sum(credits) FILTER (WHERE purpose='routine'),0),
                coalesce(sum(credits) FILTER (WHERE started_at >= $since),0),
                count(*) FILTER (WHERE started_at >= $since AND status='failed')
            FROM odds_requests WHERE started_at BETWEEN $month AND $now
        """, {"since": since, "month": now-timedelta(days=31), "now": now}).fetchone()
        quota = db.execute("""
            SELECT provider_remaining FROM odds_requests WHERE ended_at BETWEEN ? AND ?
                AND provider_remaining IS NOT NULL ORDER BY ended_at DESC LIMIT 1
        """, [since, now]).fetchone()
        remaining = quota[0] if quota else None
        last_api_pull = db.execute("""
            SELECT max(ended_at) FROM odds_requests WHERE status='success' AND ended_at <= ?
        """, [now]).fetchone()[0]
    print(f"Odds credits: {used}/{settings.rolling_credit_limit} rolling 31 days · "
          f"{routine}/{settings.routine_credit_limit} routine · {today} last 24h · "
          f"provider remaining {remaining if remaining is not None else 'unknown'}")
    if failed_odds:
        print(f"  {failed_odds} failed provider request(s)")
    cost = len(settings.markets)
    if (used + cost > settings.rolling_credit_limit or routine + cost > settings.routine_credit_limit
            or (remaining is not None and remaining < cost)):
        print("  PROBLEM: odds budget is insufficient for a configured pull")
        issues = True
    issues |= bool(failed_odds)
    upcoming = db.execute("""
        SELECT EXISTS (SELECT 1 FROM schedules
            WHERE kickoff > ? AND kickoff <= ? AND as_of < ?)
    """, [now, now + timedelta(days=8), now]).fetchone()[0]
    if upcoming and (last_api_pull is None or
                     now - last_api_pull > timedelta(hours=settings.routine_interval_hours, minutes=15)):
        print("  PROBLEM: no recent successful odds API pull for the upcoming schedule")
        issues = True

    print("Freshness (last successful refresh, UTC)")
    refresh = dict(db.execute("""
        SELECT collector,max(ended_at) FROM collection_runs WHERE status='succeeded' AND ended_at <= ?
        GROUP BY collector
    """, [now]).fetchall())
    for name in COLLECTORS:
        timestamp = refresh.get(name)
        limit = timedelta(minutes=45) if name in {"schedules", "results"} else timedelta(hours=25)
        stale = timestamp is None or now - timestamp > limit
        issues |= stale
        print(f"  {name}: {timestamp.isoformat(timespec='minutes') if timestamp else 'never'}"
              f"{' · STALE' if stale else ''}")
    quote_at = db.execute("SELECT max(collected_at) FROM market_quotes WHERE collected_at <= ?", [now]).fetchone()[0]
    print(f"  last market quote: {quote_at.isoformat(timespec='minutes') if quote_at else 'none'}")
    return not issues
