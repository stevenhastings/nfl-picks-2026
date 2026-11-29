# NFL Prediction Lab cloud infrastructure

The existing CLI and forecast database remain authoritative. Run `python research_cycle.py --offline` for an offline smoke test; run without the flag for a fresh schedule and a saved pregame forecast. The private research-state branch retains SQLite and cycle reports between scheduled runs. No paid service is required by this implementation.

## Data and learning
- Archive schedule snapshots by SHA-256. A repeated byte-identical snapshot is retained once; the cycle records each attempt.
- Import verified observations via --observations JSON: game_id, url, published (timezone-aware), category, fact. Receipt time is assigned locally. Do not use observations as model inputs without a documented point-in-time feature pipeline.
- Forecasts retain original creation times; challengers are registered before generating prospective predictions. Compare identical games, exclude ties, and report Brier, accuracy and log loss.
- Fixed probability shrinkage challengers are initial hypotheses, not optimized or promoted models. Require a preregistered independent test and adequate sample before promotion.
- Maintain a ledger of failures and proposed hypotheses. Investigate opponent-adjusted EPA, starting QB, availability, weather, analyst independence and calibration. Do not claim these sources are integrated until verified collection and feature pipelines exist.

## Unattended runs
The workflow runs hourly on the default branch after review and merge; the research-state branch must exist. It restores and commits private state, and publishes the static dashboard as a workflow artifact, not a public website. Scheduled runs may be delayed. GitHub workflow permissions and storage limits apply. A fresh schedule failure skips new forecasts and is reported. Offline mode does not make live forecasts.

## Dashboard
Open dist/research.html after a run or download the workflow artifact. Existing picks site stays unchanged. The dashboard shows paired evaluation, coverage and refresh status.
