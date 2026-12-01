"""Record Windows task invocations independently of the collection database."""

import json
from datetime import datetime, timedelta
from uuid import uuid4

from .collectors.common import utc_now

COMMANDS = {
    "collection": ("collect", "all", "--current-season"),
    "predictions": ("predict", "--due"),
    "odds": ("collect", "odds"),
    "settlement": ("collect", "settlement", "--current-season"),
}
# Task intervals and grace for scheduler jitter, in seconds.
CADENCE = {"collection": (86400, 1800), "predictions": (300, 60),
           "odds": (60, 30), "settlement": (1800, 120)}


def _record(path, event):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event) + "\n")


def run(project, job, dispatch):
    started = utc_now()
    event = {"id": uuid4().hex, "job": job, "started_at": started.isoformat()}
    folder = project / "logs" / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{started.date().isoformat()}_{job}.jsonl"
    _record(path, event)
    code = 1
    try:
        code = dispatch(["--root", str(project), *COMMANDS[job]])
        return code
    except SystemExit as error:
        code = error.code if isinstance(error.code, int) else 1
        raise
    finally:
        _record(path, {**event, "ended_at": utc_now().isoformat(), "exit_code": code})


def recent(project, now):
    # Include one preceding interval so a gap spanning the 24-hour boundary is visible.
    folder = project / "logs" / "jobs"
    for days in range(4):
        date = now.date() - timedelta(days=days)
        for job in COMMANDS:
            path = folder / f"{date.isoformat()}_{job}.jsonl"
            if not path.is_file():
                continue
            events = {}
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.endswith("\n"):
                        continue
                    row = json.loads(line)
                    row["started_at"] = datetime.fromisoformat(row["started_at"])
                    ended = row.get("ended_at")
                    row["ended_at"] = datetime.fromisoformat(ended) if ended else None
                    events[row["id"]] = row
            yield from events.values()
