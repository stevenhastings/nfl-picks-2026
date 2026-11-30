import csv
from pathlib import Path

from .common import Records, schedule_rows

VENUES = Path(__file__).with_name("venues.csv")


def venue_id(row):
    # Some London games have been assigned Jacksonville's ID by the feed.
    if "tottenham" in row["stadium"].casefold():
        return "LON02"
    return row["stadium_id"]


def catalog():
    with VENUES.open(encoding="utf-8", newline="") as stream:
        return {row["stadium_id"]: row for row in csv.DictReader(stream)}


def collect(context):
    games, collected = schedule_rows(context)
    venues = catalog()
    rows = {}
    for game in games:
        key = venue_id(game)
        if key not in venues:
            raise ValueError(f"Missing venue coordinates for {key!r}: {game['stadium']}")
        rows[key] = {**venues[key], "stadium": game["stadium"]}
    yield Records("nfl-lab:venue-catalog", collected, list(rows.values()))
