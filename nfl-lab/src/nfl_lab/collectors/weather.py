"""Collect available stadium readings and optional near-term weather forecasts."""

import json
from datetime import timedelta
from urllib.parse import urlencode

from .common import Records, SCHEDULE_URL, kickoff, schedule_rows, utc_now
from .stadiums import catalog, venue_id

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def collect(context):
    games, collected = schedule_rows(context)
    venues = catalog()
    observed = []
    upcoming = []
    for game in games:
        venue = venues[venue_id(game)]
        roof = game["roof"]
        if venue["roof_type"] == "fixed" or roof in {"closed", "dome"}:
            continue
        if venue["roof_type"] == "retractable" and roof != "open":
            continue
        start = kickoff(game)
        if game["home_score"] and (game["temp"] or game["wind"]):
            observed.append({
                "game_id": game["game_id"], "weather_at": start,
                "temperature_f": game["temp"], "wind_mph": game["wind"], "kind": "observed",
                "source_record": game,
            })
        if not context.weather_forecasts or start is None:
            continue
        if collected < start < collected + timedelta(days=3):
            upcoming.append((game, venue, start))
    yield Records(SCHEDULE_URL, collected, observed)

    for index, (game, venue, start) in enumerate(upcoming):
        hour = start.replace(minute=0)
        params = {
            "latitude": venue["latitude"], "longitude": venue["longitude"],
            "hourly": "temperature_2m,wind_speed_10m",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
            "timezone": "GMT", "forecast_days": 4,
        }
        url = f"{FORECAST_URL}?{urlencode(params)}"
        target = context.work / f"weather-{index}.json"
        context.fetch(url, target)
        fetched = utc_now()
        response = json.loads(target.read_text(encoding="utf-8"))
        hourly = response["hourly"]
        offset = hourly["time"].index(hour.strftime("%Y-%m-%dT%H:%M"))
        yield Records(url, fetched, [{
            "game_id": game["game_id"], "weather_at": hour,
            "temperature_f": hourly["temperature_2m"][offset],
            "wind_mph": hourly["wind_speed_10m"][offset], "kind": "forecast",
            "source_record": response,
        }])
