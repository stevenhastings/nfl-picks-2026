"""Run an expanding-history weekly Elo backtest against the closing market."""

from datetime import timedelta

from .baselines import Elo, call, market_probability
from .grading import bet_outcome, calibration_table, fmt, score, summarize
from .predict import history, records


def run(db, start, end):
    games = records(db.execute("""
        WITH calendar AS (
            SELECT * FROM schedules WHERE season BETWEEN ? AND ? AND kickoff IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        ), cutoffs AS (
            SELECT DISTINCT season,week,min(kickoff) OVER (PARTITION BY season,week) AS first_kickoff
            FROM calendar
        ), published AS (
            SELECT s.*, c.first_kickoff FROM schedules s JOIN cutoffs c USING (season,week)
            WHERE s.as_of < c.first_kickoff - INTERVAL '2 hours'
              AND (s.published_at IS NULL OR s.published_at < c.first_kickoff - INTERVAL '2 hours')
            QUALIFY row_number() OVER (PARTITION BY s.game_id ORDER BY s.collected_at DESC,s.run_id DESC)=1
        ), finals AS (
            SELECT * FROM results
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        ), market AS (
            SELECT * FROM closing_lines
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY collected_at DESC,run_id DESC)=1
        )
        SELECT s.game_id, s.season,s.week,s.kickoff,p.game_id IS NOT NULL AS known_matchup,
            p.home_team,p.away_team,p.location,c.first_kickoff,
            f.home_score, f.away_score, m.closing_spread AS spread, m.closing_total AS total,
            m.closing_home_moneyline AS home_moneyline, m.closing_away_moneyline AS away_moneyline
        FROM calendar s JOIN cutoffs c USING (season,week)
        LEFT JOIN published p USING (game_id)
        LEFT JOIN finals f USING (game_id) LEFT JOIN market m USING (game_id)
        ORDER BY s.season,s.week,s.kickoff,s.game_id
    """, [start, end]))
    samples = []
    coverage = {}
    active_week = None
    for game in games:
        year, week = game["season"], game["week"]
        key = (year, week)
        cutoff = game["first_kickoff"] - timedelta(hours=2)
        if active_week != key:
            rating = Elo()
            for observation in history(db, cutoff):
                if (observation["season"], observation["week"]) < key:
                    rating.add(observation)
            active_week = key
        counts = coverage.setdefault(year, {"finals": 0, "ties": 0, "without_closing": 0, "without_schedule": 0})
        if game["home_score"] is None:
            continue
        counts["finals"] += 1
        counts["ties"] += game["home_score"] == game["away_score"]
        if not game["known_matchup"]:
            counts["without_schedule"] += 1
            continue
        closing_probability = market_probability(game)
        if closing_probability is None:
            counts["without_closing"] += 1
            continue
        model = rating.forecast(game["home_team"], game["away_team"], game["location"])
        for name, probability in (("elo", model["home_probability"]), ("market", closing_probability)):
            spread, total = game["spread"], game["total"]
            home, away = game["home_score"], game["away_score"]
            actual, correct, brier, loss = score(probability, home, away)
            spread_call = call(model["margin"], spread, "home", "away") if name == "elo" else None
            total_call = call(model["total"], total, "over", "under") if name == "elo" else None
            samples.append({
                "season": year, "model_id": name, "actual_home_win": actual, "correct": correct,
                "home_win_probability": probability, "brier": brier, "log_loss": loss,
                "ats": bet_outcome(spread_call, None if spread is None else home-away-spread, "home"),
                "totals": bet_outcome(total_call, None if total is None else home+away-total, "over"),
                "spread_clv": None, "total_clv": None,
            })
    return samples, coverage


def render(samples, coverage, start, end):
    lines = [
        f"# {start}–{end} NFL baseline walk-forward backtest", "",
        "Elo starts at 1500 and expands chronologically from the 2015 backfill. It uses only prior-week "
        "results available two hours before each test week's first kickoff. Ratings use K=20 and 55 points "
        "of home-field advantage, with zero at neutral sites. Totals use the mean of prior observed scores.", "",
        "The market benchmark uses nflverse closing lines at kickoff. It removes vig from two-sided American "
        "moneylines and falls back to the closing spread with a fixed logistic scale of 0.15. The Elo model "
        "does not use closing lines to estimate probability, margin, or total. ATS and totals in this report "
        "compare Elo's outputs with closing prices for evaluation. The market has no ATS or totals calls "
        "against its own line. Pregame quotes are unavailable for historical CLV.", "",
        "Each comparison uses the same games. Game-win metrics and calibration exclude tied finals. "
        "ATS and totals are W–L–P. ECE uses ten equal-width probability bins.", "",
        "| Season | Model | Scored games | Accuracy | Brier | Log loss | ECE | ATS | Totals |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for year in [*range(start, end + 1), None]:
        for model in ("elo", "market"):
            rows = [row for row in samples if row["model_id"] == model and (year is None or row["season"] == year)]
            metrics = summarize(rows)
            lines.append(
                f"| {year or 'All'} | {model} | {metrics['n']} | {fmt(metrics['accuracy'])} | "
                f"{fmt(metrics['brier'])} | {fmt(metrics['log_loss'])} | {fmt(metrics['ece'])} | "
                f"{'–'.join(map(str, metrics['ats'])) if model == 'elo' else '—'} | "
                f"{'–'.join(map(str, metrics['totals'])) if model == 'elo' else '—'} |"
            )
    lines.extend([
        "", "## Coverage", "",
        "| Season | Final games | Ties | Closing probability missing | Matchup unavailable at freeze |",
        "|---|---:|---:|---:|---:|",
    ])
    for year, row in coverage.items():
        lines.append(f"| {year} | {row['finals']} | {row['ties']} | {row['without_closing']} | {row['without_schedule']} |")
    for model in ("elo", "market"):
        lines.extend(["", f"## Calibration for {model}", "",
                      *calibration_table(summarize([row for row in samples if row["model_id"] == model]))])
    return "\n".join(lines) + "\n"
