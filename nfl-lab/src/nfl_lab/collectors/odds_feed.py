"""The Odds API transport and NFL market normalization."""

import json
from datetime import datetime
from email.utils import parsedate_to_datetime
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINT = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
SUPPORTED_MARKETS = {"h2h", "spreads", "totals"}
TEAMS = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL",
    "Buffalo Bills": "BUF", "Carolina Panthers": "CAR", "Chicago Bears": "CHI",
    "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE", "Dallas Cowboys": "DAL",
    "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX",
    "Kansas City Chiefs": "KC", "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC",
    "Los Angeles Rams": "LA", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN",
    "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
    "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT",
    "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB",
    "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}


class RequestFailed(Exception):
    def __init__(self, reason, headers=None, *, pause=60):
        super().__init__(reason)
        self.headers = headers or {}
        self.pause = pause


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def fetch(key, markets):
    query = urlencode({"apiKey": key, "regions": "us", "markets": ",".join(markets),
                       "oddsFormat": "american", "dateFormat": "iso"})
    request = Request(f"{ENDPOINT}?{query}", headers={"User-Agent": "nfl-lab/0.1"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            headers = response.headers
            try:
                events = json.load(response)
            except (ValueError, UnicodeError):
                raise RequestFailed("invalid odds response", headers) from None
    except HTTPError as error:
        pause = 43200 if error.code in {401, 403} else 900 if error.code == 429 else 60
        raise RequestFailed(f"provider HTTP {error.code}", error.headers, pause=pause) from None
    except (URLError, OSError):
        raise RequestFailed("odds connection failed") from None
    if not isinstance(events, list):
        raise RequestFailed("invalid odds response", headers)
    return events, headers


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.utcoffset() is not None else None


def retry_seconds(value, captured, default):
    try:
        return max(default, int(value))
    except (TypeError, ValueError):
        try:
            return max(default, (parsedate_to_datetime(value) - captured).total_seconds())
        except (TypeError, ValueError):
            return default


def _number(row, key):
    value = row.get(key)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) else None


def _market_values(key, outcomes, home, away):
    prices = {row.get("name"): row for row in outcomes if isinstance(row, dict)}
    if key == "h2h":
        lines = [_number(prices.get(team, {}), "price") for team in (home, away)]
        if all(line is not None and line == int(line) and abs(line) >= 100 for line in lines):
            return {"home_moneyline": int(lines[0]), "away_moneyline": int(lines[1])}
    if key == "spreads":
        lines = [_number(prices.get(team, {}), "point") for team in (home, away)]
        if all(line is not None for line in lines) and lines[0] == -lines[1]:
            return {"spread": -lines[0]}
    if key == "totals":
        lines = [_number(prices.get(side, {}), "point") for side in ("Over", "Under")]
        if lines[0] is not None and lines[0] > 0 and lines[0] == lines[1]:
            return {"total": lines[0]}
    return {}


def quote(event, priority, captured, kickoff):
    books = {item.get("key"): item for item in (event.get("bookmakers") or []) if isinstance(item, dict)}
    for name in priority:
        book = books.get(name)
        if not book:
            continue
        values = {}
        updates = []
        for market in (book.get("markets") or []):
            if not isinstance(market, dict):
                continue
            updated = timestamp(market.get("last_update")) or timestamp(book.get("last_update"))
            if updated is None or updated > captured or updated >= kickoff:
                continue
            fields = _market_values(market.get("key"), (market.get("outcomes") or []),
                                    event.get("home_team"), event.get("away_team"))
            if fields:
                values.update(fields)
                updates.append(updated)
        if values:
            return {"source": f"the-odds-api:{name}", "quoted_at": max(updates), **values}
    return None
