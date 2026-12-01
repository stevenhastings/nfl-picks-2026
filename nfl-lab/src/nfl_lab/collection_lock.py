"""Coordinate DuckDB writers and journal timeouts until the database is writable."""

import json
from contextlib import contextmanager
from uuid import uuid4

from filelock import FileLock, Timeout

from .collectors.common import utc_now

WAIT_SECONDS = 120


@contextmanager
def writer_lock(data_dir, collectors, ingest_mode="live"):
    started = utc_now()
    lock = FileLock(str(data_dir / ".collection.lock"))
    try:
        lock.acquire(timeout=WAIT_SECONDS, poll_interval=min(0.5, WAIT_SECONDS))
    except Timeout:
        # DuckDB may still be open in the owning process. Publish a durable
        # record outside the database and reconcile it under the next writer lock.
        queue = data_dir / "lock-skips"
        queue.mkdir(exist_ok=True)
        for collector in collectors:
            run_id = uuid4().hex
            final = queue / f"{run_id}.json"
            staged = final.with_suffix(".tmp")
            staged.write_text(json.dumps({
                "run_id": run_id, "collector": collector, "started_at": started.isoformat(),
                "ended_at": utc_now().isoformat(), "ingest_mode": ingest_mode,
                "error": f"Collection lock still held after {WAIT_SECONDS:g} seconds; skipped.",
            }), encoding="utf-8")
            staged.replace(final)
        raise Timeout(str(data_dir / ".collection.lock")) from None
    try:
        yield
    finally:
        lock.release()


def pending_skips(data_dir):
    for path in sorted((data_dir / "lock-skips").glob("*.json")):
        try:
            yield path, json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            # A concurrent writer may have just reconciled the entry.
            continue


def flush_skips(db, data_dir):
    for path, skip in pending_skips(data_dir):
        db.execute("""
            INSERT INTO collection_runs (run_id,collector,attempt,started_at,ended_at,status,row_count,
                error,ingest_mode,as_of,as_of_method,raw_row_count)
            VALUES (?,?,0,?,?,'skipped',0,?,?,?,'collection_time',0)
            ON CONFLICT (run_id) DO NOTHING
        """, [skip["run_id"], skip["collector"], skip["started_at"], skip["ended_at"],
              skip["error"], skip["ingest_mode"], skip["started_at"]])
        path.unlink()
