"""NFL schedule, forecasting, analyst-consensus, and recordkeeping utilities."""

from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
import statistics
import tempfile
import urllib.request
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs" / "runs"
SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
EASTERN = ZoneInfo("America/New_York")
UTC = timezone.utc

TEAM_ALIASES = {
    "ARZ": "ARI", "JAC": "JAX", "LA": "LAR", "OAK": "LV", "SD": "LAC",
    "STL": "LAR", "WSH": "WAS", "WASHINGTON": "WAS", "COMMANDERS": "WAS",
    "ARIZONACARDINALS": "ARI", "ATLANTAFALCONS": "ATL", "BALTIMORERAVENS": "BAL",
    "BUFFALOBILLS": "BUF", "CAROLINAPANTHERS": "CAR", "CHICAGOBEARS": "CHI",
    "CINCINNATIBENGALS": "CIN", "CLEVELANDBROWNS": "CLE", "DALLASCOWBOYS": "DAL",
    "DENVERBRONCOS": "DEN", "DETROITLIONS": "DET", "GREENBAYPACKERS": "GB",
    "HOUSTONTEXANS": "HOU", "INDIANAPOLISCOLTS": "IND", "JACKSONVILLEJAGUARS": "JAX",
    "KANSASCITYCHIEFS": "KC", "LOSANGELESCHARGERS": "LAC", "LACHARGERS": "LAC",
    "LOSANGELESRAMS": "LAR", "LARAMS": "LAR", "LASVEGASRAIDERS": "LV",
    "MIAMIDOLPHINS": "MIA", "MINNESOTAVIKINGS": "MIN", "NEWENGLANDPATRIOTS": "NE",
    "NEWORLEANSSAINTS": "NO", "NEWYORKGIANTS": "NYG", "NEWYORKJETS": "NYJ",
    "PHILADELPHIAEAGLES": "PHI", "PITTSBURGHSTEELERS": "PIT",
    "SANFRANCISCO49ERS": "SF", "SEATTLESEAHAWKS": "SEA",
    "TAMPABAYBUCCANEERS": "TB", "TENNESSEETITANS": "TEN",
    "WASHINGTONCOMMANDERS": "WAS",
    "CARDINALS": "ARI", "FALCONS": "ATL", "RAVENS": "BAL", "BILLS": "BUF",
    "PANTHERS": "CAR", "BEARS": "CHI", "BENGALS": "CIN", "BROWNS": "CLE",
    "COWBOYS": "DAL", "BRONCOS": "DEN", "LIONS": "DET", "PACKERS": "GB",
    "TEXANS": "HOU", "COLTS": "IND", "JAGUARS": "JAX", "CHIEFS": "KC",
    "CHARGERS": "LAC", "RAMS": "LAR", "RAIDERS": "LV", "DOLPHINS": "MIA",
    "VIKINGS": "MIN", "PATRIOTS": "NE", "SAINTS": "NO", "GIANTS": "NYG",
    "JETS": "NYJ", "EAGLES": "PHI", "STEELERS": "PIT", "49ERS": "SF",
    "SEAHAWKS": "SEA", "BUCCANEERS": "TB", "TITANS": "TEN",
}
TEAM_CODES = {
    "ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN",
    "DET", "GB", "HOU", "IND", "JAX", "KC", "LAC", "LAR", "LV", "MIA",
    "MIN", "NE", "NO", "NYG", "NYJ", "PHI", "PIT", "SEA", "SF", "TB",
    "TEN", "WAS",
}
DEFAULTS = {
    "season": 2026,
    "refresh_live_data": False,
    "schedule_url": SCHEDULE_URL,
    "elo": {"initial_rating": 1500.0, "k_factor": 20.0, "home_advantage": 55.0},
    "features": {"form_games": 4, "form_shrinkage_games": 3.0, "pregame_hours": 24},
    "analysts": {"prior_games": 20.0, "max_weight_ratio": 3.0},
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_utc(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must include a timezone")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def parse_aware_datetime(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp with a timezone") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset")
    return parsed.astimezone(UTC)


def canonical_team(value: str) -> str:
    token = re.sub(r"[^A-Z0-9]", "", value.upper())
    code = TEAM_ALIASES.get(token, token)
    if code not in TEAM_CODES:
        raise ValueError(f"unknown NFL team: {value!r}")
    return code


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    config_path = Path(path) if path else ROOT / "config.json"
    if not config_path.exists():
        return json.loads(json.dumps(DEFAULTS))
    config = json.loads(config_path.read_text(encoding="utf-8"))
    merged = json.loads(json.dumps(DEFAULTS))
    for key, value in config.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def _schedule_datetime(row: dict[str, str]) -> datetime:
    day = datetime.strptime(row["gameday"], "%Y-%m-%d").date()
    time_text = row.get("gametime", "").strip()
    if not time_text:
        raise ValueError("schedule row has no kickoff time")
    time_value = datetime.strptime(time_text, "%H:%M").time()
    return datetime.combine(day, time_value, tzinfo=EASTERN).astimezone(UTC)


def read_schedule(path: Path | str) -> tuple[list[dict[str, Any]], list[str]]:
    """Read regular-season games; rows without a published kickoff are excluded."""
    games: list[dict[str, Any]] = []
    warnings: list[str] = []
    missing_kickoff_ids: list[str] = []
    seen: set[str] = set()
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"game_id", "season", "game_type", "week", "gameday", "gametime",
                    "away_team", "home_team", "away_score", "home_score", "location"}
        missing = required.difference(reader.fieldnames or [])
        if missing:
            raise ValueError(f"schedule is missing columns: {', '.join(sorted(missing))}")
        for line, row in enumerate(reader, start=2):
            if row["game_type"] != "REG":
                continue
            game_id = row["game_id"].strip()
            if not game_id or game_id in seen:
                raise ValueError(f"line {line}: missing or duplicate game_id {game_id!r}")
            seen.add(game_id)
            try:
                away, home = canonical_team(row["away_team"]), canonical_team(row["home_team"])
                if away == home:
                    raise ValueError("home and away teams must differ")
                id_parts = game_id.split("_")
                if len(id_parts) >= 4:
                    try:
                        id_away, id_home = canonical_team(id_parts[-2]), canonical_team(id_parts[-1])
                    except ValueError:
                        id_away = id_home = None
                    if id_away is not None and (id_away != away or id_home != home):
                        raise ValueError(
                            f"game_id orientation ({id_away} at {id_home}) does not match "
                            f"schedule ({away} at {home})"
                        )
                season, week = int(row["season"]), int(row["week"])
                kickoff = _schedule_datetime(row)
                away_text, home_text = row["away_score"].strip(), row["home_score"].strip()
                if bool(away_text) != bool(home_text):
                    raise ValueError("only one final score is present")
                final = None
                if away_text:
                    away_value, home_value = float(away_text), float(home_text)
                    if not away_value.is_integer() or not home_value.is_integer():
                        raise ValueError("final scores must be whole numbers")
                    away_score, home_score = int(away_value), int(home_value)
                    if away_score < 0 or home_score < 0:
                        raise ValueError("final scores cannot be negative")
                    final = {"away": away_score, "home": home_score}
                games.append({
                    "game_id": game_id,
                    "season": season,
                    "week": week,
                    "gameday": row["gameday"],
                    "kickoff_utc": iso_utc(kickoff),
                    "kickoff_et": kickoff.astimezone(EASTERN).isoformat(timespec="minutes"),
                    "away": away,
                    "home": home,
                    "venue": row.get("stadium", ""),
                    "neutral": row.get("location", "").strip().lower() == "neutral",
                    "final": final,
                    "source_away": row["away_team"],
                    "source_home": row["home_team"],
                })
            except (ValueError, OverflowError) as exc:
                if "no kickoff time" in str(exc):
                    missing_kickoff_ids.append(game_id)
                    continue
                raise ValueError(f"line {line} ({game_id}): {exc}") from exc
    if not games:
        raise ValueError("schedule contains no usable regular-season games")
    if missing_kickoff_ids:
        examples = ", ".join(missing_kickoff_ids[:5])
        warnings.append(
            f"Excluded {len(missing_kickoff_ids)} regular-season rows without kickoff times "
            f"(examples: {examples})"
        )
    return games, warnings


def download_schedule(url: str, destination: Path | str) -> tuple[int, list[str]]:
    request = urllib.request.Request(url, headers={"User-Agent": "NFL-Season-Platform/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 200:
            raise RuntimeError(f"schedule request failed with HTTP {response.status}")
        content = response.read()
    if not content.startswith(b"game_id,"):
        raise ValueError("downloaded schedule is not the expected nflverse CSV")
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
        temp_path = Path(handle.name)
        handle.write(content)
    try:
        games, warnings = read_schedule(temp_path)
        if not games:
            raise ValueError("downloaded schedule has no valid games")
        temp_path.replace(target)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    return len(games), warnings


def initialize_database(path: Path | str) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS games (
            game_id TEXT PRIMARY KEY,
            season INTEGER NOT NULL,
            week INTEGER NOT NULL,
            kickoff_utc TEXT NOT NULL,
            kickoff_et TEXT NOT NULL,
            away TEXT NOT NULL,
            home TEXT NOT NULL,
            venue TEXT NOT NULL,
            neutral INTEGER NOT NULL,
            final_away INTEGER,
            final_home INTEGER,
            source_away TEXT NOT NULL,
            source_home TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pick_revisions (
            pick_id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id TEXT NOT NULL REFERENCES games(game_id),
            analyst TEXT NOT NULL,
            source_group TEXT NOT NULL,
            pick_team TEXT NOT NULL,
            predicted_away INTEGER NOT NULL,
            predicted_home INTEGER NOT NULL,
            published_at TEXT NOT NULL,
            received_at TEXT NOT NULL,
            source_url TEXT NOT NULL,
            batch_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_picks_game_received
            ON pick_revisions(game_id, received_at);
        CREATE INDEX IF NOT EXISTS ix_picks_analyst_group
            ON pick_revisions(analyst, source_group, received_at);
        CREATE TABLE IF NOT EXISTS forecast_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            season INTEGER NOT NULL,
            week INTEGER NOT NULL,
            model_name TEXT NOT NULL,
            model_metadata TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS forecast_games (
            snapshot_id TEXT NOT NULL REFERENCES forecast_snapshots(snapshot_id),
            game_id TEXT NOT NULL REFERENCES games(game_id),
            home_win_probability REAL NOT NULL,
            predicted_home INTEGER NOT NULL,
            predicted_away INTEGER NOT NULL,
            vote_share_home REAL,
            vote_share_away REAL,
            source_coverage REAL NOT NULL,
            consensus_margin REAL,
            median_margin REAL,
            disagreement REAL,
            PRIMARY KEY(snapshot_id, game_id)
        );
        CREATE INDEX IF NOT EXISTS ix_forecasts_game_snapshot
            ON forecast_games(game_id, snapshot_id);
    """)
    return connection


def sync_games(connection: sqlite3.Connection, games: Iterable[dict[str, Any]]) -> None:
    with connection:
        for game in games:
            final = game["final"]
            connection.execute("""
                INSERT INTO games (
                    game_id, season, week, kickoff_utc, kickoff_et, away, home, venue,
                    neutral, final_away, final_home, source_away, source_home
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    season=excluded.season, week=excluded.week,
                    kickoff_utc=excluded.kickoff_utc, kickoff_et=excluded.kickoff_et,
                    away=excluded.away, home=excluded.home, venue=excluded.venue,
                    neutral=excluded.neutral, final_away=excluded.final_away,
                    final_home=excluded.final_home, source_away=excluded.source_away,
                    source_home=excluded.source_home
            """, (
                game["game_id"], game["season"], game["week"], game["kickoff_utc"],
                game["kickoff_et"], game["away"], game["home"], game["venue"],
                int(game["neutral"]), final["away"] if final else None,
                final["home"] if final else None, game["source_away"], game["source_home"],
            ))


def _db_games(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute("SELECT * FROM games ORDER BY kickoff_utc, game_id").fetchall()
    return [dict(row) for row in rows]


def _game_final(game: dict[str, Any]) -> bool:
    return game.get("final_away") is not None and game.get("final_home") is not None


def _update_elo(ratings: dict[str, float], game: dict[str, Any], config: dict[str, Any]) -> None:
    elo = config["elo"]
    home_rating = ratings.get(game["home"], elo["initial_rating"])
    away_rating = ratings.get(game["away"], elo["initial_rating"])
    advantage = 0.0 if game["neutral"] else elo["home_advantage"]
    expected_home = 1.0 / (1.0 + 10.0 ** (-((home_rating + advantage) - away_rating) / 400.0))
    home_score, away_score = game["final_home"], game["final_away"]
    actual_home = 0.5 if home_score == away_score else float(home_score > away_score)
    margin = abs(home_score - away_score)
    mov = math.log1p(margin) * 2.2 / (0.001 * abs(home_rating - away_rating) + 2.2)
    change = elo["k_factor"] * mov * (actual_home - expected_home)
    ratings[game["home"]] = home_rating + change
    ratings[game["away"]] = away_rating - change


def build_features(games: list[dict[str, Any]], config: dict[str, Any] | None = None) -> dict[str, dict[str, float]]:
    """Build features with only final games at least 24h before each kickoff."""
    config = config or load_config()
    ordered = sorted(games, key=lambda item: (item["kickoff_utc"], item["game_id"]))
    initial = config["elo"]["initial_rating"]
    ratings: dict[str, float] = defaultdict(lambda: initial)
    history: dict[str, deque[dict[str, Any]]] = defaultdict(
        lambda: deque(maxlen=config["features"]["form_games"])
    )
    last_played: dict[str, datetime] = {}
    features: dict[str, dict[str, float]] = {}
    processed = 0
    ratings_season: int | None = None
    for game in ordered:
        kickoff = datetime.fromisoformat(game["kickoff_utc"])
        cutoff = kickoff - timedelta(hours=config["features"]["pregame_hours"])
        while processed < len(ordered):
            previous = ordered[processed]
            previous_kickoff = datetime.fromisoformat(previous["kickoff_utc"])
            if previous_kickoff >= cutoff:
                break
            processed += 1
            if not _game_final(previous):
                continue
            if previous["season"] != ratings_season:
                if ratings_season is not None:
                    for team in list(ratings):
                        ratings[team] = initial + 0.75 * (ratings[team] - initial)
                ratings_season = previous["season"]
            _update_elo(ratings, previous, config)
            for team, pf, pa in (
                (previous["home"], previous["final_home"], previous["final_away"]),
                (previous["away"], previous["final_away"], previous["final_home"]),
            ):
                history[team].append({"margin": pf - pa, "pf": pf, "pa": pa})
                last_played[team] = previous_kickoff
        if game["season"] != ratings_season:
            if ratings_season is not None:
                for team in list(ratings):
                    ratings[team] = initial + 0.75 * (ratings[team] - initial)
            ratings_season = game["season"]
        home_games = list(history[game["home"]])
        away_games = list(history[game["away"]])
        shrink = config["features"]["form_shrinkage_games"]
        n_recent = config["features"]["form_games"]
        home_form = sum(item["margin"] for item in home_games) / (len(home_games) + shrink)
        away_form = sum(item["margin"] for item in away_games) / (len(away_games) + shrink)
        home_pf = (sum(item["pf"] for item in home_games) + shrink * 22.0) / (len(home_games) + shrink)
        home_pa = (sum(item["pa"] for item in home_games) + shrink * 22.0) / (len(home_games) + shrink)
        away_pf = (sum(item["pf"] for item in away_games) + shrink * 22.0) / (len(away_games) + shrink)
        away_pa = (sum(item["pa"] for item in away_games) + shrink * 22.0) / (len(away_games) + shrink)
        rest_home = min(14.0, max(0.0, (kickoff - last_played[game["home"]]).total_seconds() / 86400)) if game["home"] in last_played else 7.0
        rest_away = min(14.0, max(0.0, (kickoff - last_played[game["away"]]).total_seconds() / 86400)) if game["away"] in last_played else 7.0
        features[game["game_id"]] = {
            "elo_edge": ratings[game["home"]] - ratings[game["away"]] + (0.0 if game["neutral"] else config["elo"]["home_advantage"]),
            "form_diff": home_form - away_form,
            "rest_diff": rest_home - rest_away,
            "home_flag": 0.0 if game["neutral"] else 1.0,
            "expected_home": (home_pf + away_pa) / 2.0,
            "expected_away": (away_pf + home_pa) / 2.0,
            "home_games": float(min(len(home_games), n_recent)),
            "away_games": float(min(len(away_games), n_recent)),
        }
    return features


def _sigmoid(value: float) -> float:
    value = max(-35.0, min(35.0, value))
    return 1.0 / (1.0 + math.exp(-value))


def _fit_logistic(rows: list[tuple[list[float], int]], names: list[str]) -> dict[str, Any]:
    if not rows:
        raise ValueError("cannot fit model without non-tied completed games")
    try:
        from sklearn.linear_model import LogisticRegression
    except ImportError as exc:
        raise RuntimeError("scikit-learn is required; install dependencies with `pip install -r requirements.txt`") from exc
    width = len(names)
    means = [sum(x[j] for x, _ in rows) / len(rows) for j in range(width)]
    scales = []
    for j in range(width):
        variance = sum((x[j] - means[j]) ** 2 for x, _ in rows) / len(rows)
        scales.append(math.sqrt(variance) or 1.0)
    normalized = [[(x[j] - means[j]) / scales[j] for j in range(width)] for x, _ in rows]
    estimator = LogisticRegression(C=100.0, solver="lbfgs", max_iter=2000, tol=1e-8)
    estimator.fit(normalized, [label for _, label in rows])
    return {
        "feature_names": names,
        "means": means,
        "scales": scales,
        "intercept": float(estimator.intercept_[0]),
        "coefficients": [float(value) for value in estimator.coef_[0]],
        "training_games": len(rows),
    }


def _features_vector(features: dict[str, float], model_name: str) -> list[float]:
    if model_name == "elo":
        return [features["elo_edge"]]
    if model_name == "form":
        return [features["form_diff"], features["rest_diff"], features["home_flag"]]
    raise ValueError(f"unknown model: {model_name}")


def fit_models(games: list[dict[str, Any]], features: dict[str, dict[str, float]], through_season: int) -> dict[str, dict[str, Any]]:
    outcomes = [
        game for game in games
        if game["season"] <= through_season and _game_final(game)
        and game["final_home"] != game["final_away"] and game["game_id"] in features
    ]
    models: dict[str, dict[str, Any]] = {}
    for name, names in (("elo", ["elo_edge"]), ("form", ["form_diff", "rest_diff", "home_flag"])):
        rows = [(_features_vector(features[game["game_id"]], name), int(game["final_home"] > game["final_away"])) for game in outcomes]
        models[name] = _fit_logistic(rows, names)
    return models


def predict_probability(model: dict[str, Any], features: dict[str, float]) -> float:
    vector = _features_vector(features, "elo" if len(model["feature_names"]) == 1 else "form")
    normalized = [(x - mean) / scale for x, mean, scale in zip(vector, model["means"], model["scales"])]
    return _sigmoid(model["intercept"] + sum(c * x for c, x in zip(model["coefficients"], normalized)))


def metrics(predictions: Iterable[tuple[float, int]]) -> dict[str, float | int | None]:
    rows = list(predictions)
    if not rows:
        return {"games": 0, "accuracy": None, "brier": None, "log_loss": None}
    eps = 1e-15
    accuracy = sum((prob >= 0.5) == bool(actual) for prob, actual in rows) / len(rows)
    brier = sum((prob - actual) ** 2 for prob, actual in rows) / len(rows)
    log_loss = -sum(actual * math.log(max(eps, prob)) + (1 - actual) * math.log(max(eps, 1 - prob)) for prob, actual in rows) / len(rows)
    return {"games": len(rows), "accuracy": accuracy, "brier": brier, "log_loss": log_loss}


def _calibrator(validation: list[tuple[float, int]]) -> dict[str, Any] | None:
    if len(validation) < 20:
        return None
    rows = [([math.log(max(1e-12, min(1 - 1e-12, probability)) / max(1e-12, 1 - probability))], label)
            for probability, label in validation]
    return _fit_logistic(rows, ["raw_logit"])


def _calibrate(calibrator: dict[str, Any] | None, probability: float) -> float:
    if calibrator is None:
        return probability
    value = math.log(max(1e-12, min(1 - 1e-12, probability)) / max(1e-12, 1 - probability))
    normalized = (value - calibrator["means"][0]) / calibrator["scales"][0]
    return _sigmoid(calibrator["intercept"] + calibrator["coefficients"][0] * normalized)


def _historical_predictions(games: list[dict[str, Any]], features: dict[str, dict[str, float]],
                            model: dict[str, Any], season: int) -> list[tuple[dict[str, Any], float, int]]:
    output = []
    for game in games:
        if game["season"] != season or not _game_final(game) or game["final_away"] == game["final_home"]:
            continue
        if game["game_id"] not in features:
            continue
        probability = predict_probability(model, features[game["game_id"]])
        output.append((game, probability, int(game["final_home"] > game["final_away"])))
    return output


def backtest(games: list[dict[str, Any]], config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    config = config or load_config()
    features = build_features(games, config)
    seasons = sorted({game["season"] for game in games})
    reports = []
    for test_season in seasons:
        train_through, validation_season = test_season - 2, test_season - 1
        if train_through < seasons[0] or validation_season not in seasons:
            continue
        models = fit_models(games, features, train_through)
        validation_rows = {
            name: _historical_predictions(games, features, model, validation_season)
            for name, model in models.items()
        }
        validation_metrics = {name: metrics((p, y) for _, p, y in rows) for name, rows in validation_rows.items()}
        selected = min(("elo", "form"), key=lambda name: (
            validation_metrics[name]["brier"] if validation_metrics[name]["brier"] is not None else float("inf"),
            0 if name == "elo" else 1,
        ))
        validation = [(p, y) for _, p, y in validation_rows[selected]]
        calibrator = _calibrator(validation)
        test_rows = _historical_predictions(games, features, models[selected], test_season)
        reports.append({
            "test_season": test_season,
            "train_through": train_through,
            "validation_season": validation_season,
            "selected_model": selected,
            "validation": validation_metrics,
            "test_raw": metrics((p, y) for _, p, y in test_rows),
            "test_experimental_calibration": metrics((_calibrate(calibrator, p), y) for _, p, y in test_rows),
            "calibration_fitted_on_games": len(validation),
        })
    return reports


def current_model(games: list[dict[str, Any]], target_season: int,
                  config: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    config = config or load_config()
    features = build_features(games, config)
    models = fit_models(games, features, target_season - 2)
    validation_rows = {
        name: _historical_predictions(games, features, model, target_season - 1)
        for name, model in models.items()
    }
    scores = {name: metrics((p, y) for _, p, y in rows) for name, rows in validation_rows.items()}
    selected = min(("elo", "form"), key=lambda name: (
        scores[name]["brier"] if scores[name]["brier"] is not None else float("inf"),
        0 if name == "elo" else 1,
    ))
    report = {
        "target_season": target_season,
        "training_through": target_season - 2,
        "validation_season": target_season - 1,
        "selected_model": selected,
        "validation_metrics": scores,
        "probabilities_calibrated": False,
        "model": models[selected],
        "features": features,
    }
    return report, features


def _pick_from_text(text: str, away: str, home: str) -> tuple[str, int, int]:
    match = re.fullmatch(r"\s*(.+?)\s*,?\s+(\d{1,2})\s*-\s*(\d{1,2})\s*", text)
    if not match:
        raise ValueError("pick must look like 'Seahawks, 27-21'")
    team_text, first, second = match.groups()
    first_score, second_score = int(first), int(second)
    if first_score > 99 or second_score > 99:
        raise ValueError("predicted scores must be between 0 and 99")
    if team_text.strip().upper() == "TIE":
        if first_score != second_score:
            raise ValueError("TIE prediction must have equal scores")
        return "TIE", first_score, second_score
    team = canonical_team(team_text)
    if team not in {away, home}:
        raise ValueError(f"picked {team} is not in this game ({away} at {home})")
    if first_score < second_score:
        raise ValueError("write the picked team's predicted score first")
    if team == home:
        return team, second_score, first_score
    return team, first_score, second_score


def import_picks(connection: sqlite3.Connection, csv_path: Path | str,
                 received_at: datetime | None = None) -> dict[str, Any]:
    received = received_at or utc_now()
    if received.tzinfo is None or received.utcoffset() is None:
        raise ValueError("receipt time must include a timezone")
    received = received.astimezone(UTC)
    games = {row["game_id"]: dict(row) for row in connection.execute("SELECT * FROM games")}
    errors: list[str] = []
    prepared: list[tuple[Any, ...]] = []
    seen: set[tuple[str, str]] = set()
    batch_id = str(uuid.uuid4())
    with Path(csv_path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"game_id", "analyst", "pick", "published_at", "source_url", "source_group"}
        missing = required.difference(reader.fieldnames or [])
        if missing:
            raise ValueError(f"pick file is missing columns: {', '.join(sorted(missing))}")
        for line, row in enumerate(reader, start=2):
            pick_text = (row.get("pick") or "").strip()
            if not pick_text:
                continue
            label = f"line {line}"
            try:
                game_id = (row.get("game_id") or "").strip()
                game = games.get(game_id)
                if not game:
                    raise ValueError(f"unknown game_id {game_id!r}")
                if row.get("season", "").strip() and int(row["season"]) != game["season"]:
                    raise ValueError(f"season does not match scheduled game {game_id}")
                if row.get("week", "").strip() and int(row["week"]) != game["week"]:
                    raise ValueError(f"week does not match scheduled game {game_id}")
                for side in ("away", "home"):
                    submitted_team = (row.get(side) or "").strip()
                    if submitted_team and canonical_team(submitted_team) != game[side]:
                        raise ValueError(f"{side} team does not match scheduled game {game_id}")
                analyst = (row.get("analyst") or "").strip()
                group = (row.get("source_group") or "").strip()
                source_url = (row.get("source_url") or "").strip()
                if not analyst or not group:
                    raise ValueError("analyst and source_group are required")
                if not re.match(r"^https?://\S+$", source_url, re.IGNORECASE):
                    raise ValueError("source_url must be an http(s) URL")
                published = parse_aware_datetime(row.get("published_at", ""), "published_at")
                kickoff = datetime.fromisoformat(game["kickoff_utc"])
                if published >= kickoff:
                    raise ValueError("publication timestamp must be before kickoff")
                if received >= kickoff:
                    raise ValueError("post-kickoff imports are rejected")
                team, predicted_away, predicted_home = _pick_from_text(pick_text, game["away"], game["home"])
                identity = (game_id, analyst.casefold())
                if identity in seen:
                    raise ValueError(f"duplicate analyst/game row for {analyst}")
                seen.add(identity)
                prepared.append((
                    game_id, analyst, group, team, predicted_away, predicted_home,
                    iso_utc(published), iso_utc(received), source_url, batch_id,
                ))
            except ValueError as exc:
                errors.append(f"{label}: {exc}")
    if errors:
        raise ValueError("pick batch rejected; nothing imported:\n" + "\n".join(errors))
    if not prepared:
        return {"imported": 0, "ignored_empty": True, "batch_id": batch_id}
    with connection:
        connection.executemany("""
            INSERT INTO pick_revisions (
                game_id, analyst, source_group, pick_team, predicted_away,
                predicted_home, published_at, received_at, source_url, batch_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, prepared)
    return {"imported": len(prepared), "ignored_empty": False, "batch_id": batch_id}


def _analyst_performance(connection: sqlite3.Connection, before: datetime,
                         config: dict[str, Any]) -> tuple[dict[str, dict[str, float]], int]:
    before_iso = iso_utc(before)
    rows = connection.execute("""
        SELECT p.*,
               g.kickoff_utc, g.final_away, g.final_home, g.away, g.home
        FROM pick_revisions p JOIN games g ON g.game_id = p.game_id
        WHERE g.final_away IS NOT NULL AND g.final_home IS NOT NULL
          AND g.kickoff_utc < ? AND p.received_at < g.kickoff_utc
          AND p.published_at < g.kickoff_utc
        ORDER BY p.received_at, p.pick_id
    """, (before_iso,)).fetchall()
    latest: dict[tuple[str, str], sqlite3.Row] = {}
    for row in rows:
        latest[(row["game_id"], row["analyst"].casefold())] = row
    counts: dict[str, dict[str, float]] = defaultdict(lambda: {"correct": 0.0, "games": 0.0, "bias_sum": 0.0})
    for row in latest.values():
        actual = row["final_home"] - row["final_away"]
        predicted = row["predicted_home"] - row["predicted_away"]
        correct = row["pick_team"] == ("TIE" if actual == 0 else row["home"] if actual > 0 else row["away"])
        record = counts[row["analyst"].casefold()]
        record["correct"] += float(correct)
        record["games"] += 1
        record["bias_sum"] += actual - predicted
    prior = config["analysts"]["prior_games"]
    max_ratio = config["analysts"]["max_weight_ratio"]
    stats: dict[str, dict[str, float]] = {}
    for analyst, record in counts.items():
        skill = (record["correct"] + 0.5 * prior) / (record["games"] + prior)
        stats[analyst] = {
            "weight": min(max_ratio, max(1.0 / max_ratio, 1.0 + 2.0 * (skill - 0.5))),
            "bias": record["bias_sum"] / (record["games"] + prior),
            "games": record["games"],
        }
    groups = connection.execute("SELECT DISTINCT source_group FROM pick_revisions").fetchall()
    return stats, len(groups)


def analyst_consensus(connection: sqlite3.Connection, game: dict[str, Any],
                      config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or load_config()
    target_kickoff = datetime.fromisoformat(game["kickoff_utc"])
    records = connection.execute("""
        SELECT * FROM pick_revisions
        WHERE game_id = ? AND received_at < ? AND published_at < ?
        ORDER BY received_at, pick_id
    """, (game["game_id"], game["kickoff_utc"], game["kickoff_utc"])).fetchall()
    latest: dict[str, sqlite3.Row] = {}
    for row in records:
        latest[row["analyst"].casefold()] = row
    if not latest:
        return {
            "vote_share_home": None, "vote_share_away": None, "coverage": 0.0,
            "groups_present": 0, "consensus_margin": None, "median_margin": None,
            "disagreement": None,
        }
    performance, total_groups = _analyst_performance(connection, target_kickoff, config)
    by_group: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in latest.values():
        by_group[row["source_group"]].append(row)
    home_share, adjusted_margins, raw_margins = 0.0, [], []
    group_count = len(by_group)
    for members in by_group.values():
        total_weight = sum(performance.get(member["analyst"].casefold(), {}).get("weight", 1.0) for member in members)
        for member in members:
            performance_row = performance.get(member["analyst"].casefold(), {"weight": 1.0, "bias": 0.0})
            weight = performance_row["weight"] / total_weight / group_count
            if member["pick_team"] == game["home"]:
                home_share += weight
            elif member["pick_team"] == "TIE":
                home_share += 0.5 * weight
            raw_margin = member["predicted_home"] - member["predicted_away"]
            raw_margins.append(raw_margin)
            adjusted_margins.append((raw_margin + performance_row["bias"], weight))
    margin = sum(value * weight for value, weight in adjusted_margins)
    values = [value for value, _ in adjusted_margins]
    return {
        "vote_share_home": home_share,
        "vote_share_away": 1.0 - home_share,
        "coverage": group_count / total_groups if total_groups else 0.0,
        "groups_present": group_count,
        "consensus_margin": margin,
        "median_margin": statistics.median(values) if values else None,
        "disagreement": statistics.pstdev(values) if len(values) > 1 else 0.0 if values else None,
    }


def _score_projection(features: dict[str, float], model_name: str) -> tuple[int, int]:
    if model_name == "elo":
        margin = features["elo_edge"] * 0.025
    else:
        margin = 2.2 * features["home_flag"] + 0.45 * features["form_diff"] + 0.15 * features["rest_diff"]
    total = features["expected_home"] + features["expected_away"]
    home = max(0, int(round((total + margin) / 2.0)))
    away = max(0, int(round((total - margin) / 2.0)))
    return home, away


def make_forecast(connection: sqlite3.Connection, season: int, week: int,
                  config: dict[str, Any] | None = None,
                  created_at: datetime | None = None) -> dict[str, Any]:
    config = config or load_config()
    created = created_at or utc_now()
    if created.tzinfo is None or created.utcoffset() is None:
        raise ValueError("forecast receipt time must include a timezone")
    created = created.astimezone(UTC)
    games = _db_games(connection)
    model_report, features = current_model(games, season, config)
    selected = model_report["selected_model"]
    model = model_report["model"]
    upcoming = [game for game in games if game["season"] == season and game["week"] == week
                and datetime.fromisoformat(game["kickoff_utc"]) > created]
    if not upcoming:
        raise ValueError(f"no unstarted games found for {season} week {week}")
    snapshot_id = str(uuid.uuid4())
    prepared = []
    output_games = []
    for game in upcoming:
        probability = predict_probability(model, features[game["game_id"]])
        predicted_home, predicted_away = _score_projection(features[game["game_id"]], selected)
        consensus = analyst_consensus(connection, game, config)
        prepared.append((
            snapshot_id, game["game_id"], probability, predicted_home, predicted_away,
            consensus["vote_share_home"], consensus["vote_share_away"], consensus["coverage"],
            consensus["consensus_margin"], consensus["median_margin"], consensus["disagreement"],
        ))
        output_games.append({
            "game_id": game["game_id"], "kickoff_et": game["kickoff_et"],
            "away": game["away"], "home": game["home"],
            "away_win_probability": 1.0 - probability, "home_win_probability": probability,
            "predicted_away": predicted_away, "predicted_home": predicted_home,
            **consensus,
        })
    metadata = {key: value for key, value in model_report.items() if key not in {"model", "features"}}
    with connection:
        connection.execute("""
            INSERT INTO forecast_snapshots
                (snapshot_id, created_at, season, week, model_name, model_metadata)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (snapshot_id, iso_utc(created), season, week, selected, json.dumps(metadata, sort_keys=True)))
        connection.executemany("""
            INSERT INTO forecast_games (
                snapshot_id, game_id, home_win_probability, predicted_home, predicted_away,
                vote_share_home, vote_share_away, source_coverage, consensus_margin,
                median_margin, disagreement
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, prepared)
    result = {
        "snapshot_id": snapshot_id,
        "created_at": iso_utc(created),
        "season": season,
        "week": week,
        "model": selected,
        "validation": model_report["validation_metrics"],
        "probabilities_conditioned_on_no_tie": True,
        "probabilities_calibrated": False,
        "games": output_games,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"forecast_{season}_week_{week:02d}_{created.strftime('%Y%m%dT%H%M%SZ')}.json"
    output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def evaluate(connection: sqlite3.Connection) -> dict[str, Any]:
    rows = connection.execute("""
        SELECT g.game_id, g.season, g.week, g.kickoff_utc, g.away, g.home,
               g.final_away, g.final_home, f.home_win_probability,
               f.predicted_home, f.predicted_away, f.snapshot_id, s.created_at
        FROM games g JOIN forecast_games f ON f.game_id = g.game_id
        JOIN forecast_snapshots s ON s.snapshot_id = f.snapshot_id
        WHERE g.final_away IS NOT NULL AND g.final_home IS NOT NULL
          AND s.created_at < g.kickoff_utc
        ORDER BY g.kickoff_utc, s.created_at
    """).fetchall()
    latest: dict[str, sqlite3.Row] = {}
    for row in rows:
        latest[row["game_id"]] = row
    settled = [row for row in latest.values() if row["final_home"] != row["final_away"]]
    report = metrics((row["home_win_probability"], int(row["final_home"] > row["final_away"])) for row in settled)
    if settled:
        report["home_score_mae"] = sum(abs(row["predicted_home"] - row["final_home"]) for row in settled) / len(settled)
        report["away_score_mae"] = sum(abs(row["predicted_away"] - row["final_away"]) for row in settled) / len(settled)
        report["score_mae"] = sum(
            abs(row["predicted_home"] - row["final_home"]) + abs(row["predicted_away"] - row["final_away"])
            for row in settled
        ) / (2 * len(settled))
    else:
        report.update({"home_score_mae": None, "away_score_mae": None, "score_mae": None})
    report["forecast_games"] = [{
        "game_id": row["game_id"], "season": row["season"], "week": row["week"],
        "home_probability": row["home_win_probability"], "home_won": row["final_home"] > row["final_away"],
        "away": row["away"], "home": row["home"],
        "predicted_away": row["predicted_away"], "predicted_home": row["predicted_home"],
        "final_away": row["final_away"], "final_home": row["final_home"],
        "snapshot_id": row["snapshot_id"],
    } for row in settled]
    report["tie_games_excluded_from_probability_metrics"] = len(latest) - len(settled)
    return report


def create_template(connection: sqlite3.Connection, season: int, week: int,
                    destination: Path | str, directory_path: Path | str | None = None) -> int:
    games = connection.execute("""
        SELECT * FROM games WHERE season = ? AND week = ? ORDER BY kickoff_utc, game_id
    """, (season, week)).fetchall()
    if not games:
        raise ValueError(f"no games found for {season} week {week}")
    directory = Path(directory_path) if directory_path else ROOT / "data" / "analysts.json"
    analysts: list[dict[str, str]] = []
    if directory.exists():
        analysts = json.loads(directory.read_text(encoding="utf-8"))
    rows = []
    for game in games:
        if analysts:
            for analyst in analysts:
                source = analyst.get("source", "")
                group = "NFL.com article" if source == "article" else "NFL YouTube board" if source == "video" else ""
                rows.append({
                    "season": season, "week": week, "game_id": game["game_id"],
                    "away": game["away"], "home": game["home"], "kickoff_et": game["kickoff_et"],
                    "analyst": analyst.get("name", ""), "pick": "", "published_at": "",
                    "source_url": "", "source_group": group,
                })
        else:
            rows.append({
                "season": season, "week": week, "game_id": game["game_id"],
                "away": game["away"], "home": game["home"], "kickoff_et": game["kickoff_et"],
                "analyst": "", "pick": "", "published_at": "", "source_url": "", "source_group": "",
            })
    fields = ["season", "week", "game_id", "away", "home", "kickoff_et",
              "analyst", "pick", "published_at", "source_url", "source_group"]
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def earliest_upcoming_week(connection: sqlite3.Connection, season: int,
                           at: datetime | None = None) -> int | None:
    now = at or utc_now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("reference time must include a timezone")
    row = connection.execute("""
        SELECT MIN(week) AS week FROM games
        WHERE season = ? AND kickoff_utc > ?
    """, (season, iso_utc(now))).fetchone()
    return row["week"]


def write_json_report(name: str, report: Any) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    destination = OUTPUT_DIR / f"{name}_{utc_now().strftime('%Y%m%dT%H%M%SZ')}.json"
    destination.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return destination
