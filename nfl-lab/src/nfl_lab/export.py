"""Export frozen picks using the original skill template's header."""

import csv

from .grading import latest_grades

ALIASES = {
    "game": "game_id", "id": "game_id", "model": "model_id", "version": "model_version",
    "home": "home_team", "away": "away_team", "kickoff_utc": "kickoff",
    "freeze_time": "frozen_at", "frozen_at_utc": "frozen_at",
    "home_win_prob": "home_win_probability", "win_probability": "home_win_probability",
    "spread_line": "freeze_spread", "total_line": "freeze_total",
    "home_moneyline": "freeze_home_moneyline", "away_moneyline": "freeze_away_moneyline",
    "actual_home_score": "home_score", "actual_away_score": "away_score",
    "ats_result": "ats", "total_result": "totals", "clv": "spread_clv",
}
FIELDS = {
    "game_id", "season", "week", "home_team", "away_team", "kickoff", "frozen_at", "model_id",
    "model_version", "home_win_probability", "projected_margin", "projected_total", "spread_call",
    "total_call", "freeze_spread", "freeze_total", "freeze_home_moneyline", "freeze_away_moneyline",
    "inputs_hash", "is_late", "home_score", "away_score", "actual_home_win", "correct",
    "brier", "log_loss", "ats", "totals", "spread_clv", "total_clv", "closing_spread", "closing_total",
}


def write_log(db, project, *, template=None, output=None):
    if template is None:
        candidates = [project / "skill", project.parent / "skill"]
        template = next((root / "templates" / "predictions_log.csv" for root in candidates
                         if (root / "templates" / "predictions_log.csv").is_file()), None)
    if template is None or not template.is_file():
        raise ValueError("Skill predictions_log.csv template is missing. Supply it with --template.")
    output = output or (project / "reports" / "predictions_log.csv")
    if output.resolve() == template.resolve() or "skill" in output.resolve().parts:
        raise ValueError("Select an export path outside the skill package.")
    with template.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, [])
        dialect = stream.newlines or "\r\n"
    keys = [ALIASES.get(field.strip().lower(), field.strip().lower()) for field in header]
    unknown = sorted(set(keys) - FIELDS)
    if not header or unknown or len(set(header)) != len(header):
        detail = ", ".join(unknown) if unknown else "empty or duplicate columns"
        raise ValueError(f"Unsupported skill CSV header: {detail}. No export was written.")
    if not isinstance(dialect, str):
        dialect = "\r\n"
    rows = latest_grades(db)
    if "model_id" not in keys:
        rows = [row for row in rows if row["model_id"] == "elo"]
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator=dialect)
        writer.writerow(header)
        writer.writerows([row.get(key) for key in keys] for row in rows)
    temp.replace(output)
    return output
