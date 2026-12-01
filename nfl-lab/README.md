# NFL Prediction Lab

Milestone 1 collects public NFL data into timestamped Parquet snapshots and DuckDB. It runs locally with Python 3.11 or later. The existing prediction skill can be kept separately with its files intact.

## Install and collect on Windows

From the GitHub clone's `nfl-lab` directory in PowerShell (for example, `C:\Users\steve\nfl-picks-2026\nfl-lab`), pull `nfl-lab-v2` before starting. For a fresh database, run this sequence before registering scheduled tasks. It stops at the first failed step.

```powershell
git pull --ff-only origin nfl-lab-v2
if ($LASTEXITCODE -ne 0) { throw 'Git pull failed.' }
py -3.12 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Virtual environment setup failed.' }
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
if ($LASTEXITCODE -ne 0) { throw 'Package installation failed.' }
.\.venv\Scripts\nfl-lab.exe collect schedules --start-season 2026 --end-season 2026
if ($LASTEXITCODE -ne 0) { throw 'Schedule collection failed.' }
.\.venv\Scripts\nfl-lab.exe collect all --start-season 2015 --end-season 2026
if ($LASTEXITCODE -ne 0) { throw 'Backfill failed. See logs\collection.log.' }
.\.venv\Scripts\nfl-lab.exe verify --start-season 2015 --end-season 2026
if ($LASTEXITCODE -ne 0) { throw 'Data verification failed.' }
```

Use `collect schedules`, `collect results`, `collect stadiums`, `collect weather`, or `collect play_by_play` to run one collector. The default backfill starts in 2015 and includes all available game types through the current NFL season. Use `--start-season 2024 --end-season 2025` for a specific range or `--current-season` for the recurring refresh. The current-season shortcut rolls over on September 1 in US Eastern time. The August preseason can be requested explicitly once the source publishes it. Run the initial backfill before enabling the daily job. Backfills download full seasonal play-by-play files and can use hundreds of megabytes. Each repeated collection preserves another observation of the source.

## Unattended collection

Register the daily task at 6 a.m. local time or pass `-At '04:30'`. Both registration scripts resolve `nfl-lab` from their own location and use its `.venv\Scripts\python.exe` and working directory. The Windows account must have access to this local folder, Python installation, and the public HTTPS sources. Enter the account password at the Windows credential prompt during registration. Task Scheduler stores the task's logon credentials. Use an account permitted to log on as a batch job. Your Windows policy may require an administrator to register the job.

```powershell
.\scheduler\Register-Collection.ps1
Start-ScheduledTask -TaskName 'NFL Lab Collection'
Get-ScheduledTaskInfo -TaskName 'NFL Lab Collection'
Get-Content .\logs\collection.log -Tail 20
```

For an unattended acceptance check, sign out before the next trigger. After signing in, check the task's new run time and successful result, and confirm fresh successful rows in `collection_runs` for the collectors in the daily run. The scheduled command uses the current-season shortcut and runs with the same exit codes as the manual command.

To remove only the scheduled job:

```powershell
Unregister-ScheduledTask -TaskName 'NFL Lab Collection'
```

## Sources and storage

- [nflverse schedules](https://github.com/nflverse/nfldata/blob/master/data/games.csv) provide schedules, final scores, published market fields when present, game roof status, and available observed temperature and wind. [nflverse play-by-play releases](https://github.com/nflverse/nflverse-data/releases/tag/pbp) provide seasonal Parquet files.
- The bundled venue catalog contains approximate stadium coordinates and physical roof classifications. Game-level roof information governs retractable roofs. Weather collection skips fixed domes, feed-reported dome and closed-roof games, and retractable roofs without confirmation they were open. New venue identifiers fail with an explicit error until the catalog is updated.
- Live collection uses `weather_forecasts: true` in `config.yaml` to fetch near-kickoff hourly forecasts from the [Open-Meteo Forecast API](https://open-meteo.com/en/docs) for eligible games starting within three days. The daily live collection task requests forecasts. Historical backfills use nflverse observations. Set the flag to `false` to disable forecast requests. In 2022, the feed supplied readings for 107 of 284 games. The 81 other outdoor games and 10 open-roof games had neither temperature nor wind in the feed. The other 86 games were listed as closed-roof or dome. Enable the free forecast endpoint only for use permitted by its [terms](https://open-meteo.com/en/terms). Open-Meteo requires no key for eligible free use and requires attribution. The historical backfill has no point-in-time forecast archive.
- Raw snapshots are written to `data/raw/<collector>/<run_id>/`. Seasonal play-by-play snapshots preserve all source columns. Other collectors store source records in a Parquet JSON payload. DuckDB contains typed working tables named for the collectors and `collection_runs`. Play-by-play working rows reference their full raw snapshot.
- Every observation includes its source and UTC collection timestamp. Source publication timestamps are nullable. Historical dates and kickoff times are separate from publication and collection timestamps. The Work Order 1B policy below describes when a backfill can be used at an earlier prediction freeze. Use the strict cutoff helper in `storage/store.py` when reading prediction inputs. Future feature builders must additionally enforce event-time eligibility and select the latest eligible revision per key.
- Failures are recorded per attempt in `data/lab.duckdb` and `logs/collection.log`. The initial attempt is followed by up to three retries with exponential backoff and honors HTTP Retry-After when present. A failed collector produces a nonzero command exit even if the others succeed. Clean rows and success status commit in one transaction per attempt. Published raw files survive failed attempts. If a process is interrupted, the next run marks its unfinished attempts failed.
- `.env.example` documents the credential policy. There are no secrets to configure for the default workflow.

Example read-only inspection after the collector process exits:

```powershell
.\.venv\Scripts\python.exe -c "import duckdb; db = duckdb.connect('data/lab.duckdb', read_only=True); db.sql('SELECT collector, attempt, status, row_count, error FROM collection_runs ORDER BY started_at DESC LIMIT 15').show()"
```

## Work Order 1B

The `team_stats`, `player_stats`, `injuries`, `rosters`, and `depth_charts` collectors use the nflverse team-stat, player-stat, injury, weekly roster, and depth chart releases. The `coaches` collector uses the home and away coach fields in the schedules feed. The clean tables have stable identifiers and common fields. Full source fields remain available through the raw files associated with each run.

Use `nfl-lab collect DATASET --start-season 2015 --end-season 2026` to backfill a single dataset. The original Task Scheduler command, `collect all --current-season`, now also collects these datasets.

- `ingest_mode` defaults to `live` for `--current-season` and `backfill` for an explicit or default historical range. Use `--ingest-mode` to set it explicitly.
- For live rows, `as_of` remains the UTC collection time. Every clean observation records its `as_of_method`. Backfilled play-by-play, team and player stats, and results use kickoff plus four hours. Coaching observations and observed weather use the same postgame rule. Matchup, venue, and kickoff fields have separate schedule availability.
- Backfilled rosters and week-indexed depth charts use the NFL calendar week, conservatively anchored at the last kickoff that week plus four hours. Timestamped depth charts use their snapshot time. Injuries use their source report timestamp, then that team's kickoff minus 24 hours (marked estimated). If a date is absent or falls after collection, the fallback is collection time. The cutoff is strict and also gates on any source publication timestamp.
- These calendar and kickoff rules estimate historical availability for walk-forward backtests. They cannot establish when a later correction first appeared upstream. Keep that distinction when comparing backtests with live freezes.
- To apply the rules to existing data, run `nfl-lab rebuild-availability`. Subsequent collections apply them automatically. The rebuild updates derived DuckDB metadata and preserves captured timestamps and all raw Parquet files.
- `roster_changes` compares adjacent same-team weekly snapshots within a roster collection attempt. It also compares actual starting-QB IDs and head-coach assignments across consecutive completed games for each franchise. Unknown assignments break the comparison. Each change inherits the later availability of its inputs.
- Missing seasonal release assets appear in `collection_gaps`. Available seasons are kept. A collector with missing releases returns a nonzero exit code and is reported as partial or unavailable.

```powershell
.\.venv\Scripts\nfl-lab.exe status
.\.venv\Scripts\nfl-lab.exe verify --start-season 2015 --end-season 2026
.\.venv\Scripts\nfl-lab.exe verify --freeze-season 2023 --freeze-week 10
```

Run diagnostics after collection exits so DuckDB can open the file read-only. Writers retry the shared lock for up to two minutes. A timeout is journaled locally and appears in diagnostics. The next writer imports the skip into `collection_runs`. Raw polls and clean content revisions are counted separately. `status` shows the latest attempt, last successful time, stored row counts, coverage spans, disk usage, and failure totals. `verify` checks season coverage, provenance, collection lineage, game and venue coverage, derived roster lineage, and the agreement between Parquet, DuckDB, and run counts. It exits nonzero on a failed check. Warnings identify source limitations and legacy history.

## Milestone 2

Run the availability rebuild once after upgrading an existing database. It separates matchup and venue information from market values and results.

```powershell
.\.venv\Scripts\nfl-lab.exe rebuild-availability
.\.venv\Scripts\nfl-lab.exe verify --freeze-season 2023 --freeze-week 10
.\.venv\Scripts\nfl-lab.exe predict --season 2026 --week 13
.\.venv\Scripts\nfl-lab.exe grade --season 2026 --week 13
.\.venv\Scripts\nfl-lab.exe backtest --start-season 2018 --end-season 2025
```

Historical matchup, kickoff, and venue records use the Monday of the NFL week in US Eastern time as the estimated publication point. Live snapshots use actual capture time. Game results remain unavailable until kickoff plus four hours. A live result captured later becomes available at capture. The `closing_lines` table stores the nflverse `closing_spread`, `closing_total`, and two `closing_*_moneyline` fields with kickoff availability. It is used for retrospective comparison and CLV. It is separate from timestamped pregame quotes.

The first on-time prediction is frozen per game and baseline. An explicit manual run after kickoff appends a late row excluded from official scoring. Official predictions preserve the precise feature cutoff, a hash and JSON record of the inputs, and the quote used at freeze. The live market baseline requires a valid pregame quote. Elo can still forecast game-win probability, projected margin, and projected total without one. With no frozen price, ATS and totals calls and CLV are blank.

To enter a sourced pregame quote, use the game ID from the schedule. The spread is the implied home margin, so a favored home team has a positive spread.

```powershell
.\.venv\Scripts\nfl-lab.exe market-quote 2026_13_AWAY_HOME --quoted-at '<ISO timestamp with offset>' --source '<source URL or identifier>' --spread 3 --total 44.5 --home-moneyline -155 --away-moneyline 135
```

Register prediction and settlement tasks from the project directory.

```powershell
.\scheduler\Register-Predictions.ps1
Get-ScheduledTaskInfo -TaskName 'NFL Lab Predictions','NFL Lab Settlement'
```

The prediction task polls every five minutes and freezes on its first run within two hours of each kickoff window. It skips games already kicked off. The settlement task collects schedules and final scores every 30 minutes, appends new grades for changed source observations, and refreshes weekly reports. Every pull retains its full raw snapshot. Live schedule and score rows append only when the latest clean content for that game changes. The collection log reports clean and raw row counts separately. The tasks can use the same Windows account as collection. To remove the jobs, use `Unregister-ScheduledTask -TaskName 'NFL Lab Predictions'` and repeat for `NFL Lab Settlement`. This leaves prediction and data files in place.

Weekly reports are archived under `reports/<season>/week_NN.md`. Current-season reports also appear at `reports/week_NN.md`. They include accuracy, Brier score, log loss, expected calibration error and 10% bins, ATS, totals, closing-line value, and matched comparisons with the closing market. Win-probability metrics exclude ties. Live ATS and totals are graded against the frozen quote and CLV is computed only when both prices exist.

The CSV exporter reads the header directly from the existing skill template and preserves that order. A missing template or an unsupported header stops the export before writing a file. Use `--template` to supply the skill's template if it lives outside the checkout.

```powershell
.\.venv\Scripts\nfl-lab.exe export --template .\skill\templates\predictions_log.csv
```

The bundled skill template has one row per pick, so its export contains the official Elo picks. The CSV converts the home-margin convention to sportsbook spreads and uses the picked team's probability. It carries frozen market inputs when present. It leaves skill-authored confidence, principles, and review notes blank.

```powershell
.\.venv\Scripts\nfl-lab.exe seed-hypotheses
.\.venv\Scripts\nfl-lab.exe export
.\.venv\Scripts\python.exe .\skill\scripts\lab.py grade .\reports\predictions_log.csv
.\.venv\Scripts\python.exe .\skill\scripts\lab.py calibrate .\reports\predictions_log.csv --exclude-late
```

The seed command reads the ledger's TESTING section. Reseeding preserves the status and evidence of canonical entries whose definitions are unchanged.

## Pregame odds

The optional collector uses The Odds API NFL endpoint. Add `ODDS_API_KEY` to the project-local `.env` or inject it as an environment variable. The injected value takes precedence. With neither value configured, the command logs a clean skip.

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\nfl-lab.exe collect odds
.\scheduler\Register-Predictions.ps1 -OddsOnly
```

The Odds task polls every minute. The collector makes ordinary pulls at most once per 12 hours and a final pull within three minutes of each known kickoff window. Games sharing that window use the same request. The schedule must already be populated. Manual runs follow the same rate limits as the scheduled task. Use `Unregister-ScheduledTask -TaskName 'NFL Lab Odds'` to remove this job.

**Windows sleep:** A final pull requires the PC to be on and awake. In **Settings → System → Power & battery → Screen and sleep**, set the plugged-in sleep timeout to **Never** during kickoff windows, and check lid-close behavior if you use a laptop. The screen can turn off. If a known kickoff passes without a successful final response, the next odds run with a configured key logs a `Missed final pre-kickoff odds pull` warning in `logs/collection.log` with the games and UTC kickoff. Monitoring begins at the first configured run. A missed pull cannot be recovered with a post-kickoff quote.

The defaults request moneyline, spread, and totals from one US region. The app reserves three credits before each request, tracks provider-reported usage, and caps its own rolling 31-day budget at 450 credits against a 500-credit plan. Routine pulls have a 240-credit sublimit, leaving capacity for final pulls. Provider quota and cooldowns can defer a pull if the key is also used elsewhere. See [provider quota documentation](https://the-odds-api.com/liveapi/guides/v4/).

Quotes from configured books are matched to the local schedule by both NFL teams and kickoff. The collector stores eligible timestamped quotes in `market_quotes`, which the existing prediction freeze already reads. It archives responses in `data/raw/odds/` and keeps the credit and kickoff-window audit in DuckDB. The final pull provides a fresh pregame quote without changing an already frozen pick or replacing the nflverse closing-line benchmark. Routine and final responses are archived separately, including when the bookmaker leaves the quote unchanged. The default 12-hour cadence supplies early-line snapshots under continuous operation. See the [early-line test plan](reports/early_line_test_plan.md) for coverage, credit math, and sample targets.

## Milestone 3 development experiments

Install the optional research dependencies and run the development sweep from this directory.

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[research,test]'
.\.venv\Scripts\nfl-lab.exe experiment
.\.venv\Scripts\python.exe -m pytest -q
```

The sweep is restricted to 2018–2024 for scoring. The 2015–2017 seasons initialize rating history and early fits. The research command has no 2025 holdout switch. The existing Milestone 2 baseline summary already includes 2025. Milestone 3 did not use those figures or that season's game rows to fit, tune, score, or select candidates.

MLflow stores the exact feature panel, the paired game-level scores, confidence intervals, weekly model parameters, source versions, and experiment dispositions under `data/mlruns/`. Use `nfl-lab experiment --panel PATH` with its logged `feature_panel.csv` and sibling `source_metadata.json` to reproduce the sweep. The generated report is `reports/milestone_3.md`. Rejected candidates are recorded in DuckDB and appended to the RETIRED section of the canonical skill ledger. Report-timestamp and estimated injury policies are scored on identical folds. The gate uses the closing market, with Elo as a diagnostic. Weekly grading can queue a proposed hypothesis from paired closing-market errors. A proposal does not trigger a model test.

## Weekly brief and job health

```powershell
.\.venv\Scripts\nfl-lab.exe brief --week 13
.\.venv\Scripts\nfl-lab.exe health
```

The brief writes `reports/briefs/<season>_week_NN.md` using the current NFL season by default. Use `--season` to select a different one. It follows the skill's market, team strength, QB, availability, situation, and environment layers. EPA/play weights all eligible pass and run plays from up to eight recent completed games equally. A missing pregame quote, starter, injury report, or forecast is labeled UNVERIFIED. No-vig probabilities require both moneylines. Reports remain local.

Health exits with code 1 for missing or late scheduled invocations, failed exits or collection attempts, lock skips, missed final odds pulls, stale refreshes, or insufficient odds credits. It uses recorded task invocation times and allows grace for launch jitter. Re-register existing tasks to collect heartbeats and allow 24 hours for the first complete window. The report uses the rolling credit limits from `config.yaml`. Run it after an active database writer finishes if DuckDB is busy.

To enable **Wake the computer to run this task** and refresh existing task actions, rerun both registration scripts with these switches:

```powershell
.\scheduler\Register-Collection.ps1 -WakeToRun -Force
.\scheduler\Register-Predictions.ps1 -WakeToRun -Force
```

`-WakeToRun` asks Task Scheduler to wake a sleeping PC. Windows must allow wake timers for the active power plan. The tasks permit starting and continuing on battery, but the Windows on-battery wake-timer policy and laptop firmware still control whether wake works. A closed lid can trigger sleep again, and a powered-off machine cannot wake through this setting. Keep the laptop plugged in for reliable kickoff pulls and verify a wake test on the actual machine. Rerun with `-Force` and omit `-WakeToRun` to clear the task setting.
