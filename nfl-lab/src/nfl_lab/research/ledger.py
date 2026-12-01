"""Store model dispositions without conflating them with the ledger hypotheses."""

import json
import re

from ..collectors.common import utc_now
from ..hypotheses import seed


def find_ledger(project):
    path = project / "skill" / "templates" / "knowledge_ledger.md"
    if not path.is_file():
        raise ValueError("The canonical skill knowledge ledger is required for this experiment.")
    return path


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS hypotheses (
            hypothesis_id VARCHAR PRIMARY KEY, statement VARCHAR NOT NULL, change_spec VARCHAR NOT NULL,
            seed_source VARCHAR NOT NULL, status VARCHAR NOT NULL, evidence VARCHAR,
            created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL
        );
        CREATE TABLE IF NOT EXISTS research_results (
            run_id VARCHAR NOT NULL, model VARCHAR NOT NULL, verdict VARCHAR NOT NULL,
            evidence JSON NOT NULL, recorded_at TIMESTAMPTZ NOT NULL, PRIMARY KEY (run_id,model)
        );
    """)


def record(db, skill_ledger, run_id, outcomes, result_metrics, folds):
    now = utc_now()
    seed(db, skill_ledger)
    initialize(db)
    for name, decision in outcomes.items():
        relevant = result_metrics[result_metrics["model"] == name]
        evidence = json.dumps({
            **decision, "metrics": json.loads(relevant.to_json(orient="records")), "holdout_used": False,
        })
        db.execute("INSERT INTO research_results VALUES (?, ?, ?, ?, ?)", [
            run_id, name, decision["verdict"], evidence, now,
        ])
    last = next(row for row in reversed(folds) if row["model"] == "elo_qb_home")
    db.execute("""
        UPDATE hypotheses SET evidence=?, updated_at=?
        WHERE hypothesis_id='H-01' AND status='testing'
    """, [json.dumps({"mlflow_run": run_id, "last_home_field_points": last["home_points"],
                       "last_home_field_elo": last["home_elo"], "holdout_used": False}), now])


def append_rejections(skill_ledger, run_id, outcomes, metrics):
    text = skill_ledger.read_text(encoding="utf-8")
    retired = re.search(r"(?m)^## RETIRED\b[^\n]*\n", text)
    if retired is None:
        raise ValueError("Skill knowledge ledger is missing its RETIRED section.")
    next_section = re.search(r"(?m)^## ", text[retired.end():])
    end = retired.end() + next_section.start() if next_section else len(text)
    section = text[retired.end():end]
    if run_id in section:
        return
    table = list(re.finditer(r"(?m)^\|[^\n]*\|\n", section))
    if not table:
        raise ValueError("Skill knowledge ledger is missing its RETIRED table.")
    pooled = metrics[metrics["season"] == "all"].set_index("model")
    date = utc_now().date().isoformat()
    rows = []
    for number, (model, verdict) in enumerate(sorted(outcomes.items()), 1):
        if verdict["verdict"] != "rejected":
            continue
        row = pooled.loc[model]
        seasons = ", ".join(verdict["qualifying_seasons"]) or "none"
        rows.append(
            f"| M3-{run_id[:8]}-{number:02d} | `{model}` candidate | Missed the closing-market gate "
            f"(qualifying seasons: {seasons}). | {int(row.games):,} games, 2018–2024. "
            f"Δ Brier {row.brier_vs_market:+.5f}; Δ log loss {row.log_loss_vs_market:+.5f}. "
            f"[Season results](../../reports/milestone_3.md). MLflow `{run_id}`. | {date} |\n"
        )
    insert_at = retired.end() + table[-1].end()
    if rows:
        skill_ledger.write_text(text[:insert_at] + "".join(rows) + text[insert_at:], encoding="utf-8")
