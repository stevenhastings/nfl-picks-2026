"""Grade official picks; preserve revisions and render calibration reports."""

from math import log
from pathlib import Path

from .baselines import market_probability
from .collectors.common import EASTERN, utc_now
from .predict import records
from .research.proposals import propose_from_grades


def score(probability, home, away):
    if home == away:
        return None, None, None, None
    actual = int(home > away)
    bounded = min(max(probability, 1e-15), 1 - 1e-15)
    return actual, int((probability >= 0.5) == bool(actual)), (probability - actual) ** 2, -log(
        bounded if actual else 1 - bounded
    )


def bet_outcome(selection, difference, positive):
    if selection is None or difference is None:
        return None
    if difference == 0:
        return "push"
    return "win" if (difference > 0) == (selection == positive) else "loss"


def line_value(selection, frozen, closing, positive):
    if selection is None or frozen is None or closing is None:
        return None
    return (closing - frozen) * (1 if selection == positive else -1)


def grade(db, *, now=None):
    now = now if now is not None else utc_now()
    games = records(db.execute("""
        WITH finals AS (
            SELECT * FROM results WHERE as_of <= $now AND collected_at <= $now
                AND (published_at IS NULL OR published_at <= $now)
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC, run_id DESC)=1
        ), closing AS (
            SELECT * FROM closing_lines WHERE as_of <= $now AND collected_at <= $now
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC, run_id DESC)=1
        )
        SELECT p.*, f.home_score, f.away_score, f.run_id AS result_run_id, coalesce(c.run_id,'') AS closing_run_id,
            c.closing_spread, c.closing_total, c.closing_home_moneyline, c.closing_away_moneyline
        FROM predictions p JOIN finals f USING (game_id) LEFT JOIN closing c USING (game_id)
        WHERE p.official_slot=1 AND p.frozen_at < $now AND p.kickoff <= $now AND NOT EXISTS (
            SELECT 1 FROM prediction_grades g WHERE g.prediction_id=p.prediction_id
              AND g.result_run_id=f.run_id AND g.closing_run_id=coalesce(c.run_id,'')
        )
    """, {"now": now}))
    latest = {
        row[0]: row[1:] for row in db.sql("""
            SELECT prediction_id, home_score, away_score, closing_spread, closing_total,
                closing_market_probability
            FROM prediction_grades
            QUALIFY row_number() OVER (
                PARTITION BY prediction_id ORDER BY graded_at DESC, result_run_id DESC, closing_run_id DESC
            )=1
        """).fetchall()
    } if games else {}
    inserted = 0
    updated_weeks = set()
    for row in games:
        home, away = row["home_score"], row["away_score"]
        actual, correct, brier, loss = score(row["home_win_probability"], home, away)
        spread, total = row["freeze_spread"], row["freeze_total"]
        closing_probability = market_probability({
            "spread": row["closing_spread"], "home_moneyline": row["closing_home_moneyline"],
            "away_moneyline": row["closing_away_moneyline"],
        })
        state = (home, away, row["closing_spread"], row["closing_total"], closing_probability)
        if latest.get(row["prediction_id"]) == state:
            continue
        db.execute("""
            INSERT INTO prediction_grades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            row["prediction_id"], row["result_run_id"], row["closing_run_id"], now, home, away,
            actual, correct, brier, loss,
            bet_outcome(row["spread_call"], None if spread is None else home-away-spread, "home"),
            bet_outcome(row["total_call"], None if total is None else home+away-total, "over"),
            line_value(row["spread_call"], spread, row["closing_spread"], "home"),
            line_value(row["total_call"], total, row["closing_total"], "over"),
            row["closing_spread"], row["closing_total"], closing_probability,
        ])
        inserted += 1
        updated_weeks.add((row["season"], row["week"]))
    for season, week in sorted(updated_weeks):
        propose_from_grades(db, season, week)
    return inserted


def latest_grades(db):
    return records(db.sql("""
        WITH latest AS (
            SELECT * FROM prediction_grades
            QUALIFY row_number() OVER (
                PARTITION BY prediction_id ORDER BY graded_at DESC, result_run_id DESC, closing_run_id DESC
            )=1
        )
        SELECT p.*, g.* EXCLUDE (prediction_id)
        FROM predictions p LEFT JOIN latest g USING (prediction_id)
        WHERE p.official_slot=1 ORDER BY p.season,p.week,p.kickoff,p.game_id,p.model_id
    """))


def mean(values):
    valid = [value for value in values if value is not None]
    return sum(valid) / len(valid) if valid else None


def summarize(rows):
    settled = [row for row in rows if row["actual_home_win"] is not None]
    buckets = [[] for _ in range(10)]
    for row in settled:
        buckets[min(9, int(row["home_win_probability"] * 10))].append(row)
    bins = []
    for index, bucket in enumerate(buckets):
        predicted = mean(row["home_win_probability"] for row in bucket)
        observed = mean(row["actual_home_win"] for row in bucket)
        bins.append((index, len(bucket), predicted, observed))
    calibration = (sum(n * abs(p - o) for _, n, p, o in bins if n) / len(settled)) if settled else None
    return {
        "n": len(settled), "accuracy": mean(row["correct"] for row in settled),
        "brier": mean(row["brier"] for row in settled), "log_loss": mean(row["log_loss"] for row in settled),
        "ece": calibration, "bins": bins,
        "ats": [sum(row["ats"] == key for row in rows) for key in ("win", "loss", "push")],
        "totals": [sum(row["totals"] == key for row in rows) for key in ("win", "loss", "push")],
        "spread_clv": mean(row["spread_clv"] for row in rows), "total_clv": mean(row["total_clv"] for row in rows),
    }


def fmt(value):
    return "—" if value is None else f"{value:.4f}"


def calibration_table(summary):
    return [
        "| Home win probability | Games | Mean probability | Observed home win rate |",
        "|---|---:|---:|---:|",
        *[f"| {index*10}–{(index+1)*10}% | {count} | {fmt(predicted)} | {fmt(actual)} |"
          for index, count, predicted, actual in summary["bins"]],
    ]


def write_weekly_reports(db, project, *, season=None, week=None):
    all_rows = latest_grades(db)
    groups = {}
    for row in all_rows:
        if (season is None or row["season"] == season) and (week is None or row["week"] == week):
            groups.setdefault((row["season"], row["week"]), []).append(row)
    paths = []
    today = utc_now().astimezone(EASTERN).date()
    current_season = today.year - (today.month < 9)
    for (year, number), rows in groups.items():
        lines = [
            f"# {year} Week {number} prediction report", "",
            "Game-win metrics exclude ties. ATS and totals are graded against each prediction's frozen quote.",
            "Market comparisons use nflverse closing lines. Closing lines are benchmark observations at kickoff.",
            "CLV uses paired pregame and closing lines, in points. W–L–P counts exclude games without a call.",
            "", "## Calibration", "",
        ]
        for model in sorted({row["model_id"] for row in rows}):
            model_rows = [row for row in rows if row["model_id"] == model]
            stats = summarize(model_rows)
            pending = sum(row["home_score"] is None for row in model_rows)
            quoted = sum(row["market_quote_id"] is not None for row in model_rows)
            lines.extend([
                f"### {model}", "",
                f"{len(model_rows)} frozen, {pending} pending, {quoted} with a pregame market quote.",
                f"Scored games {stats['n']} · Accuracy {fmt(stats['accuracy'])} · "
                f"Brier {fmt(stats['brier'])} · Log loss {fmt(stats['log_loss'])} · ECE {fmt(stats['ece'])}",
                f"ATS {'–'.join(map(str, stats['ats']))} · Totals {'–'.join(map(str, stats['totals']))} · "
                f"Spread CLV {fmt(stats['spread_clv'])} · Total CLV {fmt(stats['total_clv'])}", "",
                *calibration_table(stats), "",
            ])
            pairs = [row for row in model_rows if row["actual_home_win"] is not None
                     and row["closing_market_probability"] is not None]
            if pairs:
                closing = [score(row["closing_market_probability"], row["home_score"], row["away_score"])
                           for row in pairs]
                lines.extend([
                    f"Matched closing market ({len(pairs)} games). "
                    f"Brier {fmt(mean(row['brier'] for row in pairs))} vs {fmt(mean(item[2] for item in closing))} · "
                    f"Log loss {fmt(mean(row['log_loss'] for row in pairs))} vs {fmt(mean(item[3] for item in closing))}.",
                    "",
                ])
        directory = project / "reports"
        name = f"week_{number:02d}.md"
        destinations = [directory / str(year) / name]
        if year == current_season:
            destinations.append(directory / name)
        for path in destinations:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text("\n".join(lines), encoding="utf-8")
            temporary.replace(path)
            paths.append(path)
    return paths
