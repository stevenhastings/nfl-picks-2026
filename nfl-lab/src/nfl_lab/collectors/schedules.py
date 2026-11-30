from .common import Records, SCHEDULE_URL, schedule_rows


def collect(context):
    rows, collected = schedule_rows(context)
    yield Records(SCHEDULE_URL, collected, rows)
