# NFL Season Platform: methodology and limitations

## Data and time

The schedule/results input is the public nflverse `games.csv` file. Only regular-season games are loaded. Home/away abbreviations are normalized, game IDs are checked against their encoded team orientation when available, duplicate IDs and partial/invalid scores are rejected, and the source's Eastern-time kickoff is converted with the `America/New_York` timezone database. Rows without a published kickoff (the earliest 1999 records in the current source snapshot) are excluded and reported; they cannot be used in a 24-hour pregame feature calculation.

Forecast features for a historical game use only completed games whose scheduled kickoffs were strictly earlier than that game's kickoff minus 24 hours. The 24-hour buffer is deliberately conservative; it avoids using same-day final scores as if they were known before kickoff. The model does not use in-game, postgame, injury, betting-line, or other features.

The bundled snapshot was retrieved from the nflverse raw CSV URL on October 25, 2026. It is a data snapshot, not a promise that the upstream feed is complete or error-free. `refresh` validates the fetched file before replacing the local snapshot and reports failures. Check `data/schedule_snapshot.json` for retrieval metadata after refreshing.

## Team probabilities

Two logistic models estimate home-win probability conditional on the game not ending tied:

- **Elo:** pregame home-minus-away Elo, including the configured 55-point home advantage except at neutral sites. Ratings start at 1500, regress 25% toward 1500 between seasons, and update after prior completed games with a margin-adjusted K-factor of 20.
- **Form:** difference in recent points margin over the prior four games, rest-day difference (clipped to 0–14), and a home-site indicator. Recent form and expected points shrink toward zero margin and 22 points per side using three prior-game equivalents.

For a target season Y, coefficients are fit on completed seasons through Y−2. Elo and form are compared on Y−1 by Brier score; Elo wins an exact tie. The chosen model is frozen for Y while team features continue to update from results available 24 hours before each kickoff. The saved model metadata includes the prior validation scores.

The sigmoid calibration experiment is trained only from the validation season and measured on the following test season in historical backtests. It is experimental, never promoted to current-season forecasts, and does not turn sparse or biased data into certainty. Forecast score projections are separate point estimates from the available model/form features; win probabilities are not derived from the analyst vote share.

`backtest` reports rolling-origin accuracy, Brier score, and log loss for the selected model on each test season, plus a separately labeled experimental-calibration result. Tied final games are omitted from probability metrics because the target probability is conditional on no tie. `evaluate` counts only the latest saved snapshot created before each settled game's kickoff, with accuracy, Brier score, log loss, and point-error measures. Rerunning a forecast never overwrites an earlier forecast snapshot.

## Analyst consensus and imports

The CSV importer treats submitted original publication timestamps as untrusted until they parse as timezone-aware timestamps before kickoff. It also records a UTC receipt time at import, requires a source URL and source group, checks matchup orientation and score formatting, ignores empty template rows, rejects duplicate analyst/game rows within a batch, and validates all populated rows before committing any of them. Receipts after kickoff are rejected. User-provided URLs are stored for provenance but are not crawled or independently authenticated.

Each revision is appended. For a specific matchup, the latest genuinely pregame revision from each analyst is the active vote. Analyst performance uses only resolved prior games with pregame submissions. Accuracy is shrunk toward 50% using the configured 20-game prior; derived analyst weights are clipped to a 3:1 maximum ratio. Historical home-margin bias is similarly shrunk toward zero. After those within-analyst adjustments, each represented source group gets equal total influence; analysts in a group split that group's share. Consensus outputs include home/away vote share, group coverage, adjusted projected margin, median margin, and spread of analyst margins. Vote share is not presented as model win probability.

The existing source data in `data/games.json` has no publication timestamps, receipt timestamps, or original source URLs. Its picks are therefore not automatically imported as pregame, confirmed analyst history. It remains untouched for the existing analyst-picks site. The data directory's analyst list is only used to prepopulate template names and broad article/video source groups.

## Limitations and improvement roadmap

- The Elo and form features are intentionally small, with hand-specified shrinkage and no injury, roster, quarterback, travel, weather, or betting-market data.
- The probability model estimates the winner conditional on no tie and does not estimate tie probability.
- Model-selection Brier scores can vary considerably by season. There are no confidence intervals, and an individual probability is not a guarantee.
- The public schedule may revise kickoff, venue, orientation, or scores. Retain a copy of the snapshot and database if provenance matters; a refresh updates schedule rows but never deletes pick revisions or forecast snapshots.
- Analyst inputs remain user-supplied. A syntactically valid source URL is not proof that a pick was actually published there.
- Forecast histories and local SQLite files are not automatically backed up. Colab storage is temporary unless `PLATFORM_DIR` is set to a mounted Drive path before setup.

Potential future work: build stronger rolling-season baselines, add uncertainty intervals and proper calibration diagnostics, validate source pages manually, retain source-file hashes, and add audited schedule-change history.
