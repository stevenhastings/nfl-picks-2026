from urllib.error import HTTPError

from .common import PBP_URL, Records, utc_now


def collect(context):
    for season in range(context.start_season, context.end_season + 1):
        source = PBP_URL.format(season=season)
        target = context.work / f"play-by-play-{season}.parquet"
        try:
            context.fetch(source, target)
        except HTTPError as error:
            if error.code == 404:
                raise ValueError(f"nflverse has no play-by-play release for {season}") from error
            raise
        yield Records(source, utc_now(), target)
