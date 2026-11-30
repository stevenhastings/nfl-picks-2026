# Work Order 1B completion report

Validated against the cloud checkout on November 29, 2026. The six new collectors loaded every season from 2015 through 2026. The roster derivation produced 53,589 observations. The checkout was tested on Linux with Python 3.12.

## Status output

```text
NFL Lab collection status (UTC)
dataset         latest attempt last successful collection     stored rows  seasons
schedules       succeeded     2026-11-29T13:47:46+00:00            3,572  2015–2026 (12)
results         succeeded     2026-11-29T13:47:47+00:00            3,364  2015–2026 (12)
play_by_play    succeeded     2026-11-29T13:47:50+00:00          591,042  2015–2026 (12)
stadiums        succeeded     2026-11-29T13:47:47+00:00               87  2015–2026 (12)
coaches         succeeded     2026-11-29T13:56:54+00:00            6,600  2015–2026 (12)
weather         succeeded     2026-11-29T13:47:47+00:00            2,083  2015–2026 (12)
team_stats      succeeded     2026-11-29T13:54:46+00:00            6,392  2015–2026 (12)
player_stats    succeeded     2026-11-29T13:57:21+00:00          211,552  2015–2026 (12)
injuries        succeeded     2026-11-29T13:55:46+00:00           64,622  2015–2026 (12)
rosters         succeeded     2026-11-29T13:57:28+00:00          527,655  2015–2026 (12)
depth_charts    succeeded     2026-11-29T13:56:52+00:00        1,783,660  2015–2026 (12)
roster_changes  succeeded     2026-11-29T13:57:28+00:00           53,589  2015–2026 (12)
History: 11 failed attempt(s), 0 incomplete attempt(s), 0 recorded source gap(s)
DuckDB: 69,218,304 bytes; raw: 271,262,643 bytes; logs: 4,790 bytes
```

## Verify output

```text
NFL Lab verification (2015–2026)
PASS schedules: season coverage
PASS schedules: provenance and cutoff
PASS schedules: collection lineage
PASS results: season coverage
PASS results: provenance and cutoff
PASS results: collection lineage
PASS play_by_play: season coverage
PASS play_by_play: provenance and cutoff
PASS play_by_play: collection lineage
PASS stadiums: season coverage
PASS stadiums: provenance and cutoff
PASS stadiums: collection lineage
PASS coaches: season coverage
PASS coaches: provenance and cutoff
PASS coaches: collection lineage
PASS weather: season coverage
PASS weather: provenance and cutoff
PASS weather: collection lineage
PASS team_stats: season coverage
PASS team_stats: provenance and cutoff
PASS team_stats: collection lineage
PASS player_stats: season coverage
PASS player_stats: provenance and cutoff
PASS player_stats: collection lineage
PASS injuries: season coverage
PASS injuries: provenance and cutoff
PASS injuries: collection lineage
PASS rosters: season coverage
PASS rosters: provenance and cutoff
PASS rosters: collection lineage
PASS depth_charts: season coverage
PASS depth_charts: provenance and cutoff
PASS depth_charts: collection lineage
PASS roster_changes: season coverage
PASS roster_changes: provenance and cutoff
PASS roster_changes: collection lineage
PASS collection bookkeeping provenance
PASS nonnegative final scores
PASS stadium coordinate bounds and roof classifications
PASS scheduled venues mapped
PASS roster change types and adjacent week lineage
PASS results: game IDs match collected schedules
PASS play_by_play: game IDs match collected schedules
PASS team_stats: game IDs match collected schedules
PASS player_stats: game IDs match collected schedules
PASS coaches: game IDs match collected schedules
PASS weather: game IDs match collected schedules
PASS play_by_play: collected final games covered
PASS team_stats: collected final games covered
PASS player_stats: collected final games covered
PASS coaches: home and away assignments for collected final games
WARN player_stats: 248 source rows without a stable player ID
WARN rosters: 154 source rows without a stable player ID
PASS raw Parquet integrity and clean row counts
WARN 21 immutable Milestone 1A Parquet files use legacy provenance; DuckDB uses collection time
Verification PASSED (0 failed checks, 3 warnings)
```

## Row counts per dataset per season

Counts use the latest stored batch for each season. They count observations at each dataset's source grain. Stadiums count mapped venues referenced by that season's schedule. Append-only totals in `status` can be higher where an additional current-season snapshot exists.

| Season | `schedules` | `results` | `play_by_play` | `stadiums` | `weather` | `team_stats` | `player_stats` | `injuries` | `rosters` | `depth_charts` | `coaches` | `roster_changes` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2015 | 267 | 267 | 48,122 | 32 | 201 | 534 | 17,613 | 5,232 | 32,098 | 37,058 | 534 | 786 |
| 2016 | 267 | 267 | 47,651 | 34 | 198 | 534 | 17,552 | 5,115 | 35,020 | 36,612 | 534 | 2,459 |
| 2017 | 267 | 267 | 47,245 | 34 | 200 | 534 | 17,477 | 5,104 | 51,321 | 36,620 | 534 | 2,338 |
| 2018 | 267 | 267 | 47,109 | 32 | 197 | 534 | 17,414 | 5,133 | 52,238 | 36,560 | 534 | 2,285 |
| 2019 | 267 | 267 | 47,260 | 34 | 196 | 534 | 17,362 | 5,392 | 51,632 | 36,308 | 534 | 4,260 |
| 2020 | 269 | 269 | 47,705 | 30 | 176 | 538 | 17,602 | 5,661 | 44,130 | 36,168 | 538 | 6,538 |
| 2021 | 285 | 285 | 49,922 | 31 | 191 | 570 | 18,969 | 5,587 | 46,696 | 37,487 | 570 | 7,294 |
| 2022 | 284 | 284 | 49,434 | 34 | 107 | 568 | 18,831 | 5,682 | 46,163 | 37,780 | 568 | 6,019 |
| 2023 | 285 | 285 | 49,665 | 33 | 158 | 570 | 18,643 | 5,599 | 45,655 | 37,327 | 570 | 5,736 |
| 2024 | 285 | 285 | 49,492 | 34 | 182 | 570 | 18,983 | 6,215 | 46,579 | 37,312 | 570 | 5,998 |
| 2025 | 285 | 285 | 48,771 | 30 | 189 | 570 | 19,422 | 6,068 | 46,849 | 554,215 | 570 | 6,128 |
| 2026 | 272 | 168 | 29,333 | 38 | 44 | 336 | 11,684 | 3,834 | 29,274 | 860,213 | 544 | 3,748 |

## Failures and gaps

- No missing season-level assets were recorded for the six new collectors. Play-by-play, team stats, player stats, and both coaching assignments covered every collected final game. The 2026 figures reflect the in-progress season and upstream publication timing.
- The first Work Order 1B run logged four player-stat failures because source rows lacked player IDs. The corrected importer preserved all 248 unidentified rows. Four roster attempts failed on a DuckDB parser error in the derived query. Both collectors passed after correction. The database also retains three earlier schedule-attempt failures from Milestone 1A.
- The roster source supplied 154 rows without a stable player ID. Those rows are stored and excluded from the inferred roster changes. Changes also exclude ambiguous same-week statuses and comparisons across missing weeks.
- Injuries in 2025 and 2026 lack source publication times (9,902 rows). Older injury releases supply `date_modified`. The 2025–2026 depth chart release uses timestamped snapshots in place of week numbers, with 2,398 rows lacking a usable timestamp. The older depth chart release supplies weeks without publication times. Backfills without source timestamps, including weekly rosters and stats, use collection time as `as_of`; they are ineligible for prediction freezes before that time.
- DuckDB migrated the earlier data to the new provenance schema. The 21 earlier raw snapshots remain intact and use their legacy schema.
- The referenced `skill/` package and a separate Work Order 1B document were absent from the cloud checkout. The implementation follows the requirements in the chat. Windows signed-out scheduling is pending the user's check.

## Disk size

| Component | Bytes | MiB |
|---|---:|---:|
| DuckDB | 69,218,304 | 66.01 |
| Raw snapshots, including retained failed attempts | 271,262,643 | 258.70 |
| Collection logs | 4,790 | 0.005 |
| Total | 340,485,737 | 324.71 |

## Run time

The first timed backfill pass took **131.777 seconds**, including retries and backoff. The successful player-stats and roster recovery pass took **13.331 seconds**. Combined timed passes took **145.108 seconds**, plus the initial 2015 team-stat smoke run (about one second). The following times are successful collection-attempt durations from DuckDB, including roster derivation in the roster duration.

| Collector | Seconds |
|---|---:|
| coaches | 1.102 |
| depth_charts | 8.247 |
| injuries | 3.134 |
| player_stats | 6.076 |
| rosters | 5.868 |
| team_stats | 4.882 |

## Tests

The repository suite passed all 23 tests. The added coverage exercises the strict backfill and live cutoff on both sides of the freeze, legacy migration, adjacent roster changes, missing seasonal assets, and missing raw files. The live `verify` output above independently checks the backfill on disk.
