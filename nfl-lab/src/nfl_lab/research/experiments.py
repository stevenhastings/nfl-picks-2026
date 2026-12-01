"""Fit each development fold independently, and score paired weekly blocks."""

import numpy as np
import pandas as pd
from scipy.special import expit, logit
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .panel import DATED_INJURY_FEATURES, FIRST_SEASON, HOLDOUT, INJURY_FEATURES, LAST_SEASON, WARMUP_START

GROUPS = {
    "epa": ["epa"], "rest": ["rest"], "qb_change": ["qb_change"],
    "injury_units": list(INJURY_FEATURES),
    "weather": ["temperature_f", "wind_mph"],
}
HOME_GRID = (0, 25, 40, 55, 65, 78.173, 90, 110, 130)
QB_GRID = (0, 0.25, 0.5, 1, 1.5)
ELO_TO_LOGIT = np.log(10) / 400
POINTS_TO_LOGIT = 0.15
C = 1.0


def validate_panel(frame):
    if (frame.empty or not frame["season"].between(WARMUP_START, LAST_SEASON).all()
            or frame["season"].eq(HOLDOUT).any()):
        raise ValueError("Research accepts only 2015–2024 data. The 2025 holdout is sealed.")
    if frame["game_id"].duplicated().any():
        raise ValueError("Research panel must have one row per game.")
    if ((frame["label_at"] <= frame["cutoff"]).any() or (frame["cutoff"] >= frame["kickoff"]).any()
            or (frame["fold_cutoff"] > frame["cutoff"]).any() or (frame["market_at"] != frame["kickoff"]).any()):
        raise ValueError("Research panel has invalid freeze, label, or closing-market timing.")


def training_rows(frame, season, week, cutoff):
    if not FIRST_SEASON <= season <= LAST_SEASON:
        raise ValueError("Testing folds must be inside 2018–2024.")
    earlier_week = (frame["season"] < season) | ((frame["season"] == season) & (frame["week"] < week))
    return frame.loc[earlier_week & (frame["label_at"] < cutoff) & frame["target"].notna()]


def _log_loss(actual, probability):
    probability = np.clip(probability, 1e-12, 1 - 1e-12)
    return np.where(actual == 1, -np.log(probability), -np.log1p(-probability))


def _elo_probability(frame, home, qb):
    return expit((frame["elo_gap"].to_numpy() + home * frame["home_field"].to_numpy()) * ELO_TO_LOGIT
                 + qb * frame["qb_margin"].fillna(0).to_numpy() * POINTS_TO_LOGIT)


def _select_elo(train, qb_options):
    actual = train["target"].to_numpy()
    candidates = []
    for home in HOME_GRID:
        for qb in qb_options:
            probability = _elo_probability(train, home, qb)
            candidates.append((np.mean(_log_loss(actual, probability)),
                               np.mean((actual - probability) ** 2), home, qb))
    _, _, home, qb = min(candidates)
    return home, qb


def _logistic(train, test, columns):
    model = make_pipeline(
        SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
        StandardScaler(), LogisticRegression(C=C, solver="lbfgs", max_iter=1000),
    )
    model.fit(train[columns], train["target"].astype(int))
    probability = model.predict_proba(test[columns])[:, 1]
    coefficients = model[-1].coef_[0]
    names = model[0].get_feature_names_out(columns)
    parameters = {
        "intercept": float(model[-1].intercept_[0]),
        "coefficients": {key: float(value) for key, value in zip(names, coefficients)},
        "median": model[0].statistics_.tolist(), "center": model[1].mean_.tolist(),
        "scale": model[1].scale_.tolist(),
    }
    return probability, parameters


def evaluate(frame):
    validate_panel(frame)
    frame = frame.copy()
    frame["market_logit"] = logit(frame["market_probability"].clip(1e-12, 1 - 1e-12))
    scoring = frame.loc[frame["season"].between(FIRST_SEASON, LAST_SEASON) & frame["target"].notna()]
    groups = {name: fields for name, fields in GROUPS.items() if scoring[fields].notna().any().any()
              and frame.loc[frame["season"] < FIRST_SEASON, fields].notna().any().any()}
    variants = {"market_recalibrated": [], **{f"market_{k}": v for k, v in groups.items()},
                "market_all": [field for fields in groups.values() for field in fields]}
    if "injury_units" in groups:
        variants["market_injury_units_dated"] = list(DATED_INJURY_FEATURES)
        variants["market_all_dated"] = [
            f"{field}_dated" if field in INJURY_FEATURES else field for field in variants["market_all"]
        ]
    predictions = []
    folds = []
    for (season, week), test in scoring.groupby(["season", "week"], sort=True):
        cutoff = test["fold_cutoff"].iloc[0]
        train = training_rows(frame, season, week, cutoff)
        if train["target"].nunique() < 2:
            raise ValueError(f"Insufficient earlier matches for {season} Week {week}.")
        probabilities = {
            "market": test["market_probability"].to_numpy(), "elo": test["elo_probability"].to_numpy(),
        }
        provenance = {
            "season": int(season), "week": int(week), "cutoff": cutoff.isoformat(),
            "n_train": len(train), "latest_label_in_training": train["label_at"].max().isoformat(),
            "last_training_game": train.sort_values(["label_at", "game_id"]).iloc[-1]["game_id"],
        }
        for name, features in variants.items():
            probabilities[name], parameters = _logistic(train, test, ["market_logit", *features])
            folds.append({**provenance, "model": name, **parameters})
        for name, grid in (("elo_tuned_home", (0,)), ("elo_qb_home", QB_GRID)):
            home, qb = _select_elo(train, grid)
            probabilities[name] = _elo_probability(test, home, qb)
            folds.append({**provenance, "model": name, "home_elo": home,
                          "home_points": home * ELO_TO_LOGIT / POINTS_TO_LOGIT, "qb_weight": qb})
        for name, probability in probabilities.items():
            result = test[["game_id", "season", "week", "target", "cutoff"]].copy()
            result["model"] = name
            result["probability"] = probability
            result["brier"] = (result["target"] - probability) ** 2
            result["log_loss"] = _log_loss(result["target"].to_numpy(), probability)
            predictions.append(result)
    return pd.concat(predictions, ignore_index=True), folds, variants


def ece(data):
    bucket = (data["probability"] * 10).astype(int).clip(upper=9)
    grouped = data.groupby(bucket).agg(predicted=("probability", "mean"), actual=("target", "mean"),
                                      games=("target", "size"))
    return ((grouped["predicted"] - grouped["actual"]).abs() * grouped["games"]).sum() / len(data)


def paired_interval(data, count, seed):
    # Resample whole NFL weeks within season so each pair and the season mix are preserved.
    rng = np.random.default_rng(seed)
    bootstrap = np.zeros(count)
    sizes = np.zeros(count)
    for _, season in data.groupby("season", sort=True):
        blocks = season.groupby("week", sort=True)["difference"].agg(["sum", "size"]).to_numpy()
        index = rng.integers(0, len(blocks), size=(count, len(blocks)))
        sums = blocks[index].sum(axis=1)
        bootstrap += sums[:, 0]
        sizes += sums[:, 1]
    return np.quantile(bootstrap / sizes, [0.025, 0.975])


def metrics(predictions, count, seed):
    rows = []
    for period, data in [*predictions.groupby("season", sort=True), ("all", predictions)]:
        models = dict(tuple(data.groupby("model", sort=True)))
        for name, model in models.items():
            score = {"season": str(period), "model": name, "games": len(model), "ece": ece(model),
                     "accuracy": ((model["probability"] >= 0.5) == model["target"]).mean()}
            benchmarks = ["market", "elo"]
            if name.startswith("market_") and name != "market_recalibrated":
                benchmarks.append("market_recalibrated")
            if name in {"market_injury_units", "market_all"} and f"{name}_dated" in models:
                benchmarks.append(f"{name}_dated")
            if name == "elo_qb_home":
                benchmarks.append("elo_tuned_home")
            for metric in ("brier", "log_loss"):
                score[metric] = model[metric].mean()
                for benchmark in benchmarks:
                    compared = model.merge(models[benchmark][["game_id", metric]], on="game_id",
                                           suffixes=("", "_baseline"), validate="one_to_one")
                    if len(compared) != len(model):
                        raise ValueError("Candidate and benchmark games must be paired.")
                    compared["difference"] = compared[metric] - compared[f"{metric}_baseline"]
                    low, high = paired_interval(compared, count, seed)
                    prefix = f"{metric}_vs_{benchmark}"
                    score.update({prefix: compared["difference"].mean(), f"{prefix}_low": low,
                                  f"{prefix}_high": high})
            rows.append(score)
    return pd.DataFrame(rows)


def verdicts(results, minimum_seasons, calibration_tolerance):
    actual_seasons = results[results["season"] != "all"]
    values = actual_seasons.set_index(["model", "season"])
    outcomes = {}
    for name, rows in actual_seasons.groupby("model"):
        if name in {"market", "elo"}:
            continue
        passing = []
        for row in rows.itertuples():
            market = values.loc[("market", row.season)]
            if (row.brier < market.brier and row.log_loss < market.log_loss
                    and row.ece <= market.ece + calibration_tolerance):
                passing.append(row.season)
        outcomes[name] = {
            "verdict": "eligible_for_holdout_review" if len(passing) >= minimum_seasons else "rejected",
            "qualifying_seasons": passing,
        }
    return outcomes
