from .seasonal import collect_seasons


def collect(context):
    yield from collect_seasons(context, "stats_team", "stats_team_week")
