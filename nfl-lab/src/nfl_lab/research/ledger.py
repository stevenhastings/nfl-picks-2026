"""Store hypotheses and append immutable experiment dispositions."""

import json
import re

from ..collectors.common import utc_now

WORKING = {
    "H-01": ("Home-field advantage is worth less than three points.",
             "Tune the Elo home-field term on earlier weeks."),
    "H-02": ("Pregame features add predictive signal beyond the closing market.",
             "Fit market-logit logistic regression with isolated feature groups."),
    "H-03": ("A starting-quarterback adjustment improves Elo.",
             "Tune a shrunk, lagged QB correction alongside the home-field term."),
}


def _testing_entries(path):
    if not path:
        return {}
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    in_testing = False
    level = 0
    records = {}
    for line in lines:
        heading = re.match(r"^(#+)\s+(.+)", line)
        if heading:
            new_level, title = len(heading[1]), heading[2]
            if re.match(r"^testing\b", title.strip("* ").lower()):
                level, in_testing = new_level, True
                continue
            if in_testing and new_level <= level:
                break
        if not in_testing:
            continue
        entry = re.match(r"^[\s|#*\-]*\b(H-\d+)\b\s*[*| :–—.\-]*(.*)", line)
        if entry and entry[2].strip():
            parts = [part.strip(" *") for part in entry[2].strip("| ").split("|") if part.strip(" *")]
            if parts:
                records[entry[1]] = (parts[0], parts[1] if len(parts) > 1 else "")
    return records


def find_ledger(project):
    return next((root / "templates" / "knowledge_ledger.md" for root in (project / "skill", project.parent / "skill")
                 if (root / "templates" / "knowledge_ledger.md").is_file()), None)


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


def record(db, project, run_id, outcomes, result_metrics, recorded_at=None):
    now = recorded_at or utc_now()
    ledger = find_ledger(project)
    entries = _testing_entries(ledger)
    source = "skill TESTING" if entries else "working descriptions"
    entries = entries or WORKING
    initialize(db)
    for key, (statement, change) in entries.items():
        db.execute("""
            INSERT INTO hypotheses VALUES (?, ?, ?, ?, 'proposed', NULL, ?, ?)
            ON CONFLICT (hypothesis_id) DO UPDATE SET
                statement=excluded.statement, change_spec=excluded.change_spec, seed_source=excluded.seed_source
        """, [key, statement, change, source, now, now])

    for name, decision in outcomes.items():
        relevant = result_metrics[result_metrics["model"] == name]
        evidence = json.dumps({
            **decision, "metrics": json.loads(relevant.to_json(orient="records")), "holdout_used": False,
        })
        db.execute("INSERT INTO research_results VALUES (?, ?, ?, ?, ?)", [
            run_id, name, decision["verdict"], evidence, now,
        ])
    # The missing v2.0 text leaves H-02 and H-03 provisional. Do not assign
    # experiment verdicts to potentially different originals if the skill appears.
    mapping = {"H-01": ["elo_tuned_home"]}
    if source == "working descriptions":
        mapping.update({"H-02": [name for name in outcomes if name.startswith("market_")],
                        "H-03": ["elo_qb_home"]})
    for key, models in mapping.items():
        relevant = {name: outcomes[name] for name in models}
        status = "testing" if key == "H-02" and any(
            result["verdict"] == "unassessable" for result in relevant.values()
        ) else "rejected" if all(result["verdict"] == "rejected" for result in relevant.values()) else "testing"
        db.execute("""
            UPDATE hypotheses SET status=?, evidence=?, updated_at=?
            WHERE hypothesis_id=? AND status IN ('proposed','testing','rejected')
        """, [status, json.dumps({"run_id": run_id, "verdicts": relevant}), now, key])
    return source


def append_rejections(project, run_id, outcomes, metrics):
    file = project / "reports" / "research_rejections.md"
    if not file.exists():
        file.write_text("# Rejected research candidates\n", encoding="utf-8")
    pooled = metrics[metrics["season"] == "all"].set_index("model")
    lines = ["", f"## MLflow run `{run_id}`", "", "| Candidate | Δ Brier vs market | Δ log loss vs market | Qualifying seasons |",
             "|---|---:|---:|---|"]
    for model, verdict in outcomes.items():
        if verdict["verdict"] != "rejected":
            continue
        row = pooled.loc[model]
        seasons = ", ".join(verdict["qualifying_seasons"]) or "None"
        lines.append(f"| {model} | {row.brier_vs_market:+.5f} | {row.log_loss_vs_market:+.5f} | {seasons} |")
    with file.open("a", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")
