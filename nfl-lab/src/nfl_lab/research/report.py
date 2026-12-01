"""Render the development results and their uncertainty."""

import pandas as pd

from .experiments import GROUPS


def _interval(row, metric, baseline):
    prefix = f"{metric}_vs_{baseline}"
    return f"{row[prefix]:+.5f} [{row[f'{prefix}_low']:+.5f}, {row[f'{prefix}_high']:+.5f}]"


def _coverage(frame):
    eligible = frame[frame["season"].between(2018, 2024) & frame["target"].notna()]
    return [
        [name, int(eligible[fields].notna().all(axis=1).sum()), len(eligible)]
        for name, fields in GROUPS.items()
    ]


def render(frame, results, folds, outcomes, run_id, metadata, seed_source, settings):
    pooled = results[results["season"] == "all"].set_index("model")
    market = pooled.loc["market"]
    count = int(market.games)
    eligible = [model for model, verdict in outcomes.items() if verdict["verdict"] == "eligible_for_holdout_review"]
    ranked = sorted([name for name in pooled.index if name not in {"market", "elo"}],
                    key=lambda name: pooled.loc[name].log_loss)
    winner = ranked[0]
    lines = [
        "# Milestone 3 · NFL baseline experiments", "",
        f"**Holdout decision:** {'Holdout review required for ' + ', '.join(eligible) if eligible else 'No candidate passed the development gate'}. "
        f"The 2025 season was sealed. Each candidate used the same {count:,} non-tied games in 2018–2024.",
        "", f"The lowest-loss candidate was `{winner}`, with a log-loss change of "
        f"{_interval(pooled.loc[winner], 'log_loss', 'market')} versus the closing market.",
        "", "## Market-first comparison", "",
        "Differences are candidate minus benchmark. Negative favors the candidate. Brackets contain "
        "pointwise 95% paired week-block bootstrap intervals. These developmental intervals are "
        "unadjusted for testing multiple variants.", "",
        "| Model | Brier | Log loss | ECE | Δ Brier vs market [95% CI] | Δ log loss vs market [95% CI] | Gate seasons |",
        "|---|---:|---:|---:|---|---|---|",
    ]
    for name in ["market", "elo", *ranked]:
        row = pooled.loc[name]
        qualifying = outcomes.get(name, {}).get("qualifying_seasons", [])
        lines.append(f"| {name} | {row.brier:.5f} | {row.log_loss:.5f} | {row.ece:.5f} "
                     f"| {_interval(row, 'brier', 'market')} | {_interval(row, 'log_loss', 'market')} "
                     f"| {', '.join(qualifying) or '—'} |")
    lines.extend([
        "", "## Market features by season", "",
        "The recalibrated market control uses only market log-odds. Comparing with that control "
        "isolates the contribution of the added features beyond refitting the market intercept and slope.", "",
        "| Season | Model | Games | Δ Brier vs raw market [95% CI] | Δ log loss vs raw market [95% CI] | "
        "Δ Brier vs recalibrated [95% CI] | Δ log loss vs recalibrated [95% CI] |",
        "|---|---|---:|---|---|---|---|",
    ])
    for _, row in results[results["model"].str.startswith("market_")].iterrows():
        control = ("— | —" if row.model == "market_recalibrated" else
                   f"{_interval(row, 'brier', 'market_recalibrated')} | {_interval(row, 'log_loss', 'market_recalibrated')}")
        lines.append(f"| {row.season} | {row.model} | {row.games} | {_interval(row, 'brier', 'market')} "
                     f"| {_interval(row, 'log_loss', 'market')} | {control} |")

    lines.extend([
        "", "## Estimated injury date sensitivity", "",
        "The `_dated` runs exclude estimated injury records before selecting the latest visible revision. "
        "Both policies use identical games and cutoffs. The table compares allowing estimates with excluding them.",
        "", "| Season | Estimated reports selected | Games with a selected estimate | Model | Δ Brier [95% CI] | Δ log loss [95% CI] |",
        "|---|---:|---:|---|---|---|",
    ])
    tested = frame[frame["season"].between(2018, 2024) & frame["target"].notna()]
    for season, games in [*tested.groupby("season", sort=True), ("all", tested)]:
        estimates = games["estimated_injury_reports"]
        for variant in ("market_injury_units", "market_all"):
            if f"{variant}_dated" not in pooled.index:
                continue
            row = results[(results["season"] == str(season)) & (results["model"] == variant)].iloc[0]
            lines.append(f"| {season} | {estimates.sum():,} | {(estimates > 0).sum():,} | {variant} | "
                         f"{_interval(row, 'brier', f'{variant}_dated')} | "
                         f"{_interval(row, 'log_loss', f'{variant}_dated')} |")

    elo_folds = pd.DataFrame([row for row in folds if row["model"].startswith("elo_")])
    lines.extend([
        "", "## Elo and home-field advantage", "",
        "The weekly grid selection minimized log loss on earlier games. Home field is zero at neutral sites. "
        "The weekly fit kept the existing Elo updates fixed and tuned the forecast adjustment. The QB modifier "
        "uses the last verified starter as a proxy for the next starter.", "",
        "| Season | Model | Median HFA (points) | Last fold HFA (Elo / points) | QB weight, last fold | "
        "Δ Brier vs market [95% CI] | Δ log loss vs market [95% CI] | Δ Brier vs Elo [95% CI] | Δ log loss vs Elo [95% CI] |",
        "|---|---|---:|---:|---:|---|---|---|---|",
    ])
    for (season, name), group in elo_folds.groupby(["season", "model"], sort=True):
        final = group.iloc[-1]
        row = results[(results["season"] == str(season)) & (results["model"] == name)].iloc[0]
        lines.append(f"| {season} | {name} | {group.home_points.median():.2f} | "
                     f"{final.home_elo:g} / {final.home_points:.2f} | {final.qb_weight:g} | "
                     f"{_interval(row, 'brier', 'market')} | {_interval(row, 'log_loss', 'market')} | "
                     f"{_interval(row, 'brier', 'elo')} | {_interval(row, 'log_loss', 'elo')} |")
    lines.extend(["", "| Elo variant | Folds below 3 points | Total folds | Last 2024 estimate |",
                  "|---|---:|---:|---:|"])
    for name, group in elo_folds.groupby("model", sort=True):
        lines.append(f"| {name} | {(group.home_points < 3 - 0.0001).sum()} | {len(group)} | "
                     f"{group.iloc[-1].home_points:.2f} points |")
    qb = pooled.loc["elo_qb_home"]
    lines.extend([
        "", f"Adding the QB adjustment to tuned home field changed pooled Brier by "
        f"{_interval(qb, 'brier', 'elo_tuned_home')} and log loss by "
        f"{_interval(qb, 'log_loss', 'elo_tuned_home')}.",
        "", "## Coverage and availability", "",
        "| Feature group | Games with both teams represented or forecast available | Scored games |",
        "|---|---:|---:|",
    ])
    for name, available, games in _coverage(frame):
        lines.append(f"| {name} | {available:,} | {games:,} |")
    weather_note = ("No eligible forecast was present, so the weather variant is unassessable."
                    if not metadata["weather_forecasts_at_freeze"] else
                    f"The scoped dataset contains {metadata['weather_forecasts_at_freeze']} eligible forecasts.")
    lines.extend([
        "", "Weather requires a same-game pre-freeze forecast at an outdoor or open-roof venue. "
        f"The stored postgame weather readings were excluded. {weather_note}",
        "", "EPA is net offensive minus allowed EPA per pass/rush play over up to eight earlier games. "
        "Rest is days since the last completed game, capped at 21 days. The QB-change feature reflects a "
        "confirmed change across the two most recent completed games. The current game's archived starter "
        "is withheld. Injury counts use the latest available injury report per player and group affected "
        "players by offense, defense, and special teams. Missing group information is preserved until fold-local "
        "median imputation with missingness indicators. Estimated injury dates retain the Work Order 1B policy.",
        "", "## Reproducibility", "",
        f"- MLflow parent run `{run_id}`. Artifacts include the bounded feature panel, weekly predictions, "
        "paired intervals, per-fold preprocessing and model parameters, source code, and configuration.",
        f"- Latest scoped source capture `{metadata['latest_source_capture_utc']}`. "
        "2015–2017 initialize rating history and the first training fold. Scoring and model selection on "
        "out-of-sample predictions use 2018–2024 only.",
        f"- The gate requires lower Brier and log loss and no worse ten-bin ECE than the closing market in at least "
        f"{settings['minimum_passing_seasons']} scored seasons. "
        f"Elo provides a diagnostic comparison. Intervals use {settings['bootstrap_samples']:,} draws with seed {settings['bootstrap_seed']}.",
        "- The logistic models are at-close benchmarks. Market log-odds come from the closing line "
        "at kickoff. Target features use data available two hours before each game, ratings and fitting "
        "are frozen before the first game of the week, and testing is chronological. "
        "Historical availability and injury timestamps are partly estimated from archived records.",
        f"- Hypotheses were seeded from {seed_source}. The canonical hypotheses stay in TESTING. Candidate dispositions are recorded separately in RETIRED.",
    ])
    return "\n".join(lines) + "\n"
