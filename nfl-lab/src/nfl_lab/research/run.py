"""Run and track the Milestone 3 development sweep."""

import json
import os
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import mlflow
import numpy as np
import pandas as pd
import sklearn
import yaml
from ..collection_lock import flush_skips, writer_lock

from ..collection import _transaction
from ..storage.store import initialize
from . import experiments, ledger, panel, report

EXPERIMENT = "NFL Lab Milestone 3 · 2018–2024 development"


def _version(project):
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=project, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() or "unavailable"


def _log_models(results, outcomes, variants, run_folds):
    for model, scores in results.groupby("model", sort=True):
        with mlflow.start_run(run_name=model, nested=True):
            decision = outcomes.get(model, {"verdict": "benchmark"})
            mlflow.set_tags({"model": model, "verdict": decision["verdict"], "holdout_used": "false"})
            columns = variants.get(model)
            if columns is not None:
                mlflow.log_params({
                    "features": ",".join(["market_logit", *columns]), "C": experiments.C,
                    "estimator": "logistic regression", "solver": "lbfgs", "max_iter": 1000,
                    "imputer": "training median with indicators", "scale": "standardize training features",
                })
            if model in {"elo_tuned_home", "elo_qb_home"}:
                mlflow.log_params({"home_grid_elo": str(experiments.HOME_GRID),
                                   "qb_weight_grid": str((0,) if model == "elo_tuned_home" else experiments.QB_GRID),
                                   "qb_shrinkage_games": 12, "selection_metric": "earlier-game log loss"})
            mlflow.log_dict([row for row in run_folds if row["model"] == model], "fold_parameters.json")
            for row in scores.to_dict(orient="records"):
                period = row.pop("season")
                row.pop("model")
                mlflow.log_metrics({
                    f"{period}.{key}": float(value) for key, value in row.items()
                    if value is not None and np.isfinite(value)
                })
    if outcomes.get("market_weather", {}).get("verdict") == "unassessable":
        with mlflow.start_run(run_name="market_weather", nested=True):
            mlflow.log_param("features", "market_logit,temperature_f,wind_mph")
            mlflow.log_param("weather_forecasts_available", 0)
            mlflow.set_tags({"verdict": "unassessable", "holdout_used": "false"})


def run(project, source_panel=None):
    data = project / "data"
    skill_ledger = ledger.find_ledger(project)
    settings = yaml.safe_load((project / "config.yaml").read_text(encoding="utf-8"))["research"]
    if source_panel:
        frame = pd.read_csv(source_panel, parse_dates=["kickoff", "cutoff", "fold_cutoff", "label_at", "market_at"])
        metadata = json.loads(source_panel.with_name("source_metadata.json").read_text(encoding="utf-8"))
    else:
        with duckdb.connect(str(data / "lab.duckdb"), read_only=True) as db:
            db.execute("SET TimeZone='UTC'")
            frame, metadata = panel.build(db, data)
    predictions, folds, variants = experiments.evaluate(frame)
    results = experiments.metrics(predictions, settings["bootstrap_samples"], settings["bootstrap_seed"])
    outcomes = experiments.verdicts(results, settings["minimum_passing_seasons"], settings["calibration_tolerance"])
    if "market_weather" not in outcomes:
        outcomes["market_weather"] = {"verdict": "unassessable", "qualifying_seasons": [],
                                      "reason": "No eligible historical pregame outdoor forecasts"}

    # MLflow disables its legacy local store by default in newer releases. This
    # explicit local URI keeps datasets and experiment records on this machine.
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    tracking = data / "mlruns"
    tracking.mkdir(exist_ok=True)
    mlflow.set_tracking_uri(tracking.resolve().as_uri())
    experiment = mlflow.set_experiment(EXPERIMENT)

    with TemporaryDirectory(prefix="nfl-lab-research-") as temporary:
        staging = Path(temporary)
        input_csv = staging / "feature_panel.csv"
        frame.to_csv(input_csv, index=False)
        metadata["panel_sha256"] = sha256(input_csv.read_bytes()).hexdigest()
        metadata["source"] = "Milestone 2 DuckDB and immutable nflverse snapshots"
        (staging / "source_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        predictions.to_csv(staging / "out_of_sample_predictions.csv", index=False)
        results.to_csv(staging / "season_metrics_and_intervals.csv", index=False)
        (staging / "fold_parameters.json").write_text(json.dumps(folds, indent=2), encoding="utf-8")
        (staging / "verdicts.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
        source = Path(__file__).resolve().parent
        code_files = sorted(source.glob("*.py")) + [source.parent / name for name in ("baselines.py", "predict.py")]
        code_hash = sha256(b"".join(path.read_bytes() for path in code_files)).hexdigest()
        seed_source = "the skill ledger TESTING section"
        with mlflow.start_run(run_name="development sweep") as parent:
            run_id = parent.info.run_id
            mlflow.log_params({
                "first_development_season": panel.FIRST_SEASON, "last_development_season": panel.LAST_SEASON,
                "warmup_start": panel.WARMUP_START, "holdout_season": panel.HOLDOUT,
                "market_benchmark": "nflverse closing", "code_commit": _version(project),
                "code_sha256": code_hash, "panel_sha256": metadata["panel_sha256"],
                "snapshot_captured_at": metadata["latest_source_capture_utc"],
                "numpy": np.__version__, "pandas": pd.__version__, "scikit_learn": sklearn.__version__,
                **settings,
            })
            mlflow.set_tags({"holdout_used": "false", "ledger_seed": seed_source})
            for path in code_files:
                mlflow.log_artifact(str(path), f"source/{path.parent.name}")
            mlflow.log_artifact(str(project / "config.yaml"), "source")
            _log_models(results, outcomes, variants, folds)
            markdown = report.render(frame, results, folds, outcomes, run_id, metadata, seed_source, settings)
            (staging / "milestone_3.md").write_text(markdown, encoding="utf-8")
            mlflow.log_artifacts(str(staging))

    with writer_lock(data, ["experiment"]):
        with duckdb.connect(str(data / "lab.duckdb")) as db:
            initialize(db)
            flush_skips(db, data)
            with _transaction(db):
                ledger.record(db, skill_ledger, run_id, outcomes, results, folds)
    reports = project / "reports"
    reports.mkdir(exist_ok=True)
    destination = reports / "milestone_3.md"
    destination.write_text(markdown, encoding="utf-8")
    ledger.append_rejections(skill_ledger, run_id, outcomes, results)
    print(f"MLflow run {run_id} · {tracking / experiment.experiment_id / run_id}")
    print(destination)
    return 0
