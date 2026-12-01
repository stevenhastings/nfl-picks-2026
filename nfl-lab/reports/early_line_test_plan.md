# Early-line test plan

Keep the 12-hour routine and three-minute final windows. The collector archives each successful provider response with its capture time and purpose. The clean quotes retain timestamped price revisions. Use the raw archive to establish that a bookmaker returned the same quote at both endpoints and to recover the spread and total prices. Each request covers the eligible games together, so the early-line test needs no additional odds requests.

With three US markets, each pull reserves three credits. Two routine pulls per day use roughly 186 credits in 31 days. The 240-credit routine sublimit leaves at least 210 credits, or 70 three-credit final pulls, under the 450-credit rolling cap. A final pull of a Thursday game can also capture a Sunday game's early line. Coverage depends on the machine being awake, the provider responding, and the selected bookmaker posting both endpoints.

## Match the snapshots

- Define the early cutoff per game as **48 hours before scheduled kickoff**. Select the latest matching bookmaker capture in the **12 hours strictly before** that cutoff. Freeze model features and availability timestamps strictly before the cutoff too. A final pull for another matchup may supply the early quote if it meets the same rule.
- Pair with the last capture from the **same bookmaker, game, market, and selected side** in the final three minutes before kickoff. Require both capture and source quote timestamps to precede kickoff. Use the same fixed book priority for all models. At the early cutoff, pick the first configured book with an eligible quote, then require that book at the final endpoint. Missing pairs are reported separately and stay outside the primary test.
- Lock the model version, feature logic, and selection rule before scoring. Record the proposed side and price at the early cutoff. Compare each model's home-win Brier score and log loss with the no-vig early market on the same games. Exclude ties from win scores. Use the closing market as a secondary benchmark.

## Score closing-line value

Use spread CLV as the primary line-movement outcome. If the model picks the home side, subtract the early implied home margin from the final implied home margin. Reverse the sign for an away pick. For example, home −3 early and home −3.5 late gives the early home pick **+0.5 points**. For totals, use final minus early for an over pick and reverse the sign for an under pick.

Report mean signed CLV, percentage beating the close, unchanged lines, and coverage. Show price movement separately when juice changes, including a moneyline comparison using changes in the selected side’s no-vig implied probability. A fixed-point CLV statistic does not capture a move in price. Use paired week-block bootstrap intervals and show results by week to expose clustering. Positive CLV is a line-movement finding. It does not establish profitability.

## When to read the results

- **8–10 regular-season weeks and roughly 100 paired games** can reveal data gaps and large effects. Treat this as an exploratory read, especially if only a small share of games produce a model pick.
- Aim for **16–18 weeks and at least 200 usable pairs** for the first decision-oriented read. Count actual matched picks for CLV and matched scored games for Brier and log loss. A model that passes on many games will need more weeks.
- A small edge takes longer. For example, detecting **0.25 spread points** with 80% power and a two-sided 5% test takes approximately **283–502 independent picks** if per-pick CLV standard deviation is 1.5–2.0 points. These are planning assumptions. Week clustering and missing pairs increase the data requirement. Estimate the observed weekly variance before setting the final sample target.

The production freeze remains two hours before kickoff. The research test will use the archived point-in-time inputs at its separate early cutoff. Keep the 2025 promotion holdout closed. This plan collects future evidence while Milestone 4 remains on hold.
