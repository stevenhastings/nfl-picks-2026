"""Fixed, deterministic baselines for forward-only NFL game predictions."""

from dataclasses import dataclass, field
from hashlib import sha256

ELO_VERSION = "1.0"
MARKET_VERSION = "1.0"
HOME_FIELD = 55.0
K_FACTOR = 20.0
MARGIN_LOGIT_SCALE = 0.15
INITIAL_TOTAL = 44.0


def moneyline_probability(line):
    return 100 / (line + 100) if line > 0 else -line / (100 - line)


def market_probability(quote):
    home, away = quote.get("home_moneyline"), quote.get("away_moneyline")
    if home and away:
        home_p, away_p = moneyline_probability(home), moneyline_probability(away)
        return home_p / (home_p + away_p)
    spread = quote.get("spread")
    if spread is None:
        return None
    return 1 / (1 + 2.718281828459045 ** (-MARGIN_LOGIT_SCALE * spread))


def franchise(team):
    return {"OAK": "LV", "STL": "LA", "SD": "LAC"}.get(team, team)


@dataclass
class Elo:
    ratings: dict = field(default_factory=dict)
    total_points: int = 0
    games: int = 0
    history_hash: str = ""

    def forecast(self, home, away, stadium_location):
        home = franchise(home)
        away = franchise(away)
        home_rating, away_rating = self.ratings.get(home, 1500.0), self.ratings.get(away, 1500.0)
        difference = home_rating - away_rating + (0 if stadium_location == "Neutral" else HOME_FIELD)
        return {
            "home_probability": 1 / (1 + 10 ** (-difference / 400)),
            "margin": difference * 0.005756462732485114 / MARGIN_LOGIT_SCALE,
            "total": self.total_points / self.games if self.games else INITIAL_TOTAL,
            "home_rating": home_rating, "away_rating": away_rating,
            "history_games": self.games, "history_hash": self.history_hash,
        }

    def add(self, row):
        home, away = franchise(row["home_team"]), franchise(row["away_team"])
        predicted = self.forecast(home, away, row["location"])["home_probability"]
        score = (1 if row["home_score"] > row["away_score"] else
                 0 if row["home_score"] < row["away_score"] else 0.5)
        update = K_FACTOR * (score - predicted)
        self.ratings[home] = self.ratings.get(home, 1500.0) + update
        self.ratings[away] = self.ratings.get(away, 1500.0) - update
        self.total_points += row["home_score"] + row["away_score"]
        self.games += 1
        observation = repr(tuple(row[key] for key in (
            "game_id", "home_team", "away_team", "location", "home_score", "away_score", "available_at"
        )))
        self.history_hash = sha256((self.history_hash + observation).encode()).hexdigest()


def call(value, line, higher, lower):
    if value is None or line is None or abs(value - line) < 1e-9:
        return None
    return higher if value > line else lower
