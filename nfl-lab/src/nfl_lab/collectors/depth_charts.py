from .seasonal import collect_seasons


def collect(context):
    yield from collect_seasons(context, "depth_charts", "depth_charts")
