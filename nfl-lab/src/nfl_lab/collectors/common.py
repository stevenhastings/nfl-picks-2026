"""Shared collector context and source download utilities."""

import csv
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from shutil import copyfileobj
from typing import Callable, Iterable
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
PBP_URL = "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_{season}.parquet"
EASTERN = ZoneInfo("America/New_York")


def utc_now():
    return datetime.now(UTC)


def download(url: str, target: Path) -> None:
    request = Request(url, headers={"User-Agent": "nfl-lab/0.1"})
    with urlopen(request, timeout=90) as response, target.open("wb") as stream:
        copyfileobj(response, stream)


@dataclass(frozen=True)
class Context:
    work: Path
    start_season: int
    end_season: int
    weather_forecasts: bool = False
    fetch: Callable[[str, Path], None] = download


@dataclass(frozen=True)
class Records:
    source: str
    collected_at: datetime
    rows: list[dict] | Path
    published_at: datetime | None = None
    season: int | None = None
    gap: str | None = None


Collector = Callable[[Context], Iterable[Records]]


def kickoff(row):
    if not row["gametime"]:
        return None
    return datetime.combine(
        date.fromisoformat(row["gameday"]),
        time.fromisoformat(row["gametime"]),
        tzinfo=EASTERN,
    ).astimezone(UTC)


def schedule_rows(context):
    target = context.work / "games.csv"
    context.fetch(SCHEDULE_URL, target)
    collected = utc_now()
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = [
            row for row in csv.DictReader(stream)
            if context.start_season <= int(row["season"]) <= context.end_season
        ]
    if not rows:
        raise ValueError("nflverse returned no schedules for the requested seasons")
    return rows, collected
