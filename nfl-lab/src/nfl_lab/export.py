"""Export frozen picks using the original skill template's header."""

import csv

from .baselines import market_probability
from .collectors.common import EASTERN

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


SKILL_FIELDS = {
    "game_date", "market_spread_home", "market_implied_home_win", "our_pick", "our_win_prob",
    "our_spread_call", "our_total_call", "market_total", "confidence", "principles_used",
    "key_drivers", "logged_at", "late_flag", "final_away_score", "final_home_score",
    "closing_spread_home", "pick_correct", "beat_closing_line", "ats_result", "total_result",
    "review_class", "lesson",
}
SKILL_RESULTS = {"win": "W", "loss": "L", "push": "push"}


def _skill_row(row):
    home = row["home_team"]
    away = row["away_team"]
    probability = row["home_win_probability"]
    pick = home if probability >= 0.5 else away
    pick_probability = max(probability, 1 - probability)
    spread = row["freeze_spread"]
    closing = row["closing_spread"]
    side = row["spread_call"]
    total = row["freeze_total"]
    home_score, away_score = row["home_score"], row["away_score"]
    settled = home_score is not None and away_score is not None
    correct = row["correct"]
    tied = settled and home_score == away_score
    clv = row["spread_clv"]
    return {
        **row,
        "game_date": row["kickoff"].astimezone(EASTERN).date().isoformat(),
        "market_spread_home": None if spread is None else -spread,
        "market_implied_home_win": market_probability({
            "spread": spread,
            "home_moneyline": row["freeze_home_moneyline"],
            "away_moneyline": row["freeze_away_moneyline"],
        }),
        "our_pick": pick,
        "our_win_prob": pick_probability,
        "our_spread_call": None if side is None or spread is None else (
            f"{home} {-spread:+g}" if side == "home" else f"{away} {spread:+g}"
        ),
        "our_total_call": None if row["total_call"] is None or total is None
        else f"{row['total_call']} {total:g}",
        "market_total": total,
        "logged_at": row["frozen_at"].isoformat(),
        "late_flag": "late" if row["is_late"] else "",
        "final_away_score": away_score,
        "final_home_score": home_score,
        "closing_spread_home": None if closing is None else -closing,
        "pick_correct": "push" if tied else correct,
        "brier": None if not settled else f"{(pick_probability - (0.5 if tied else correct)) ** 2:.4f}",
        "beat_closing_line": None if clv is None else ("even" if clv == 0 else int(clv > 0)),
        "ats_result": SKILL_RESULTS.get(row["ats"]),
        "total_result": SKILL_RESULTS.get(row["totals"]),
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
    normalized = [field.strip().lower() for field in header]
    skill_format = "our_pick" in normalized
    keys = [field if skill_format and field in SKILL_FIELDS else ALIASES.get(field, field)
            for field in normalized]
    allowed = FIELDS | SKILL_FIELDS if skill_format else FIELDS
    unknown = sorted(set(keys) - allowed)
    if not header or unknown or len(set(header)) != len(header):
        detail = ", ".join(unknown) if unknown else "empty or duplicate columns"
        raise ValueError(f"Unsupported skill CSV header: {detail}. No export was written.")
    if not isinstance(dialect, str):
        dialect = "\r\n"
    rows = latest_grades(db)
    if "model_id" not in keys:
        rows = [row for row in rows if row["model_id"] == "elo"]
    if skill_format:
        rows = [_skill_row(row) for row in rows]
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator=dialect)
        writer.writerow(header)
        writer.writerows([row.get(key) for key in keys] for row in rows)
    temp.replace(output)
    return output
