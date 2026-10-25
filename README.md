# NFL Picks 2026

## NFL season prediction platform

`NFL_Season_Blueprint.ipynb` is the standalone Colab entry point for the modeling and recordkeeping platform. Upload it to Colab and run all cells; its setup cell unpacks the source/data bundle and installs scikit-learn only if needed. It creates a separate `NFL_Season_Platform` folder and does not alter the original analyst-picks data or existing picks site.

The included nflverse schedule/results snapshot was downloaded on **October 25, 2026** (the original September 17 snapshot was not present in this workspace). It includes regular-season history and the currently published 2026 schedule/results. Keep `REFRESH_LIVE_DATA = False` to use the included snapshot, or enable it to fetch the current public CSV; refresh and validation failures are reported rather than hidden.

Local setup and workflow:

```powershell
python -m pip install -r requirements.txt
python platform_cli.py refresh --file data/nflverse_games.csv
python platform_cli.py template --season 2026 --week 3
python platform_cli.py import --file data/picks_2026_week_03.csv
python platform_cli.py forecast --season 2026 --week 3
python platform_cli.py backtest
python platform_cli.py evaluate
python -m unittest discover -s tests -v
```

Run `python platform_cli.py refresh` to download nflverse's latest schedule/results. Pick CSV imports require a team/score prediction, timezone-aware original publication time, source URL, and source group; empty template rows are skipped. The whole import batch is rejected if any populated row is invalid or arrived after kickoff. Imported revisions and saved forecast snapshots are append-only in `data/picks.sqlite`. Forecast run JSON is written under `outputs/runs/`. Copy both locations elsewhere to retain local records.

The model forecasts win probability conditional on a game not ending tied; analyst vote share is a separate consensus statistic, not a win probability. Review [METHODOLOGY.md](./METHODOLOGY.md) for the model, temporal evaluation, data limitations, and analyst-weighting rules.

The historic picks already in `data/games.json` have no reliable publication time, receipt time, or original pick-source URL. They remain available in the original static picks site but are not silently imported as verified analyst history or used to train analyst weights.

## Existing analyst-picks site

Game picks and predicted scores from 13 NFL.com analysts for Weeks 1–5 of the 2026 NFL season (79 games), with final scores, the average predicted score, the majority pick and which analyst came closest.

- **Article picks** (NFL.com written Game Picks series): Jeremy Bergman, Brooke Cersosimo, Gennaro Filice, Bobby Kownack, Dan Parr
- **Video board picks** (the "Game Preview Picks" board near the end of each NFL YouTube *Game Preview* video): Colleen Wolfe, Grant Gordon, Kevin Patra, Lance Zierlein, Bucky Brooks, Tom Grossi, Brandon Perna, Nick Shook

## Getting started

1. Install [Node.js](https://nodejs.org) 18 or newer (LTS is fine). Check it works with `node -v` in a terminal.
2. In VS Code: **File → Open Folder…** and pick this `nfl-picks-2026` folder.
3. Optional, one time: copy the four files in `vscode-setup/` into a new folder named `.vscode` in this project (they add the Ctrl+Shift+B build task, debug configurations and the Live Server recommendation). In a terminal opened in this folder:
   `mkdir .vscode; copy vscode-setup\*.json .vscode\`
4. Build the page: run `npm run build` in the terminal (**Ctrl+`**), or press **Ctrl+Shift+B** once `.vscode` is in place. Without it, **Terminal → Run Task… → npm: build** also works, since VS Code detects the npm scripts.
5. Open `dist/index.html` in a browser. With the recommended **Live Server** extension you can right-click the file and choose **Open with Live Server** so it reloads after each build.

No packages need installing; the scripts use only Node's built-in modules.

## Commands

| Command | VS Code task | What it does |
|---|---|---|
| `npm run build` | Build page (Ctrl+Shift+B, after step 3) | Writes `dist/index.html`, `dist/picks.csv` and `dist/picks.md` |
| `npm run check` | Check data | Validates the data and compares results with NFL.com's published records |
| `npm run all` | Check and build | Both, stopping if the check finds an error |

To step through a script, open the **Run and Debug** panel and pick *Debug build* or *Debug check*.

## Project layout

```
data/
  analysts.json          13 analysts, in column order, with their source (article / video)
  games.json             one record per game: schedule, line, final score, every analyst's pick
  nflverse_games.csv     regular-season schedule/results snapshot for the prediction platform
  picks.sqlite           append-only imported picks and forecast snapshots (created on first refresh)
  weeks.json             week dates, line-lock time, NFL.com season records entering each week
  article_vs_video.json  Cersosimo/Parr picks where the video card differs from the article
  video_picks.txt        raw transcription of every YouTube pick board
scripts/
  lib.js                 shared math: consensus, average prediction, misses, closest call
  build.js               builds everything in dist/
  check.js               data validation
vscode-setup/            VS Code tasks, debug configs and settings; copy into .vscode/
src/
  template.html          the interactive page; build.js injects the data at /*DATA*/
platform_core.py         schedule validation, models, analyst consensus, and SQLite records
platform_cli.py          local commands for refresh, templates, imports, forecasts, and evaluation
config.json              explicit model and shrinkage assumptions
NFL_Season_Blueprint.ipynb self-contained Colab notebook
METHODOLOGY.md            model and evaluation notes
dist/                    build output (safe to delete; rebuild any time)
```

## Data format

Each pick is a string, winner's score first:

- `"BUF 31-24"`: Buffalo wins 31-24
- `"BUF ?"`: picked Buffalo, score unknown (left out of averages and closest calls)
- `"TIE 13-13"`: predicted tie (counts as a miss)

`final` is `{ "away": 31, "home": 41, "ot": false }`, or `null` for a game not yet played.

## Adding results or a new week

- **Final score:** set the game's `final` in `data/games.json`, then build.
- **New week:** add the week to `data/weeks.json` (dates, line lock, the records NFL.com prints at the top of that week's article), add a line per game to `data/video_picks.txt`, add one record per game to `data/games.json` with all 13 picks, then run `npm run all`. The check fails if `games.json` and `video_picks.txt` disagree.

## Known gaps

- Week 2 Lions–Bills: NFL.com's article cuts off before Filice's and Kownack's scores. Both are recorded as Bills picks without a score, because the published records only add up that way.
- Week 3: NFL.com credits Cersosimo and Kownack with one more win each than their published picks and the final scores support. `npm run check` reports this as a warning.
- Cersosimo and Parr appear on the video boards as well as in the article. Their columns use the article (what NFL.com's records count); 29 differences are listed in `data/article_vs_video.json`.

## Sources

- NFL.com Game Picks, e.g. [Week 5](https://www.nfl.com/news/nfl-picks-week-5-2026-nfl-season)
- NFL on YouTube, e.g. [Bears vs Packers, 2026 Week 5 Game Preview](https://www.youtube.com/watch?v=RkYf4o2pyv4)
- Final scores: [Pro Football Reference](https://www.pro-football-reference.com/years/2026/games.htm), cross-checked against ESPN and Sportradar
