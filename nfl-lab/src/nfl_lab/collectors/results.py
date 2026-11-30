from .common import Records, SCHEDULE_URL, schedule_rows


def collect(context):
    rows, collected = schedule_rows(context)
    finals = [row for row in rows if row["away_score"] and row["home_score"]]
    yield Records(SCHEDULE_URL, collected, finals)
