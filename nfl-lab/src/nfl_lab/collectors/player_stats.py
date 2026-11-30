from .seasonal import collect_seasons


def collect(context):
    yield from collect_seasons(context, "stats_player", "stats_player_week")
