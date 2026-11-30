"""Game-level coaching assignments from nflverse schedules."""

from .common import Records, SCHEDULE_URL, schedule_rows


def collect(context):
    games, collected = schedule_rows(context)
    rows = [
        {"side": side, "game": game}
        for game in games
        for side in ("home", "away")
        if game.get(f"{side}_coach")
    ]
    yield Records(SCHEDULE_URL, collected, rows)
