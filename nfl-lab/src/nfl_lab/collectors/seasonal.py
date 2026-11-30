"""Download season-partitioned nflverse assets without altering source columns."""

import logging
from urllib.error import HTTPError

from .common import Records, utc_now

RELEASE = "https://github.com/nflverse/nflverse-data/releases/download"


def collect_seasons(context, release, prefix):
    for season in range(context.start_season, context.end_season + 1):
        url = f"{RELEASE}/{release}/{prefix}_{season}.parquet"
        target = context.work / f"{prefix}_{season}.parquet"
        try:
            context.fetch(url, target)
        except HTTPError as error:
            if error.code != 404:
                raise
            message = f"nflverse has no {prefix} release for {season}"
            logging.warning(message)
            yield Records(url, utc_now(), [], season=season, gap=message)
            continue
        yield Records(url, utc_now(), target, season=season)
