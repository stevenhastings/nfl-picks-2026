# NFL Prediction Lab — Knowledge Ledger

Last updated: [date] | Season: [year] | Through week: [N]

---

## ACTIVE principles
Applied in every prediction. Promoted only with 15–20+ games of evidence or solid research.

| ID | Principle | Evidence (games / source) | Record when cited | Added |
|---|---|---|---|---|
| P-01 | Start from the market's implied probability and adjust, rather than building from scratch. | Betting markets are widely documented as strong forecasters | – | [date] |
| P-02 | Starting QB changes outweigh almost every other single factor. | Starting assumption — track it | – | [date] |
| P-03 | Efficiency (EPA/play, success rate) predicts future results better than win-loss record. | Starting assumption — track it | – | [date] |
| P-04 | Records in one-score games and turnover margin tend to regress toward average. | Starting assumption — track it | – | [date] |

---

## TESTING hypotheses
Ideas under evaluation. Each needs a clear test and a target sample size.

| ID | Hypothesis | How we test it | Games so far | Result so far | Added |
|---|---|---|---|---|---|
| H-01 | Home field is worth less than the traditional ~3 points. | Compare home teams' results vs. market spread | 0 | – | [date] |
| H-02 | Teams on short rest (Thursday games) underperform the spread. | Track TNF results vs. spread | 0 | – | [date] |
| H-03 | Strong wind (15+ mph) favors the under. | Track totals in windy games | 0 | – | [date] |

---

## RETIRED beliefs
Kept so we don't rediscover bad ideas.

| ID | Belief | Why retired | Evidence | Retired |
|---|---|---|---|---|
| – | – | – | – | – |
| M3-b91e4304-01 | `elo_qb_home` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.01533; Δ log loss +0.03544. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-02 | `elo_tuned_home` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.01991; Δ log loss +0.04459. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-03 | `market_all` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00151; Δ log loss +0.00541. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-04 | `market_all_dated` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00151; Δ log loss +0.00541. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-05 | `market_epa` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00005; Δ log loss +0.00027. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-06 | `market_injury_units` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00104; Δ log loss +0.00492. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-07 | `market_injury_units_dated` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00104; Δ log loss +0.00492. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-08 | `market_qb_change` candidate | Missed the closing-market gate (qualifying seasons: 2024). | 1,935 games, 2018–2024. Δ Brier +0.00029; Δ log loss +0.00079. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-09 | `market_recalibrated` candidate | Missed the closing-market gate (qualifying seasons: none). | 1,935 games, 2018–2024. Δ Brier +0.00003; Δ log loss +0.00020. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |
| M3-b91e4304-10 | `market_rest` candidate | Missed the closing-market gate (qualifying seasons: 2023). | 1,935 games, 2018–2024. Δ Brier +0.00020; Δ log loss +0.00058. [Season results](../../reports/milestone_3.md). MLflow `b91e4304b42b485e8901ca7308c6e607`. | 2026-12-01 |

---

## Team notes
Short, dated, current-season notes only. Clear these out at the start of each season.

- [Team] ([date]): [note]

---

## Calibration

**Season record:** Straight up X–Y | Against spread X–Y | Totals X–Y

**Brier score (lower is better):** Ours X.XXX | Market X.XXX | Difference: +/-X.XXX

| Our win prob | Games | Actual win % | Read |
|---|---|---|---|
| 50–60% | 0 | – | – |
| 60–70% | 0 | – | – |
| 70–80% | 0 | – | – |
| 80–90% | 0 | – | – |
| 90%+ | 0 | – | – |

**Weekly trend:**

| Week | SU | ATS | Our Brier | Market Brier | Notes |
|---|---|---|---|---|---|
| – | – | – | – | – | – |

---

## Change log
- [date]: [what changed and why]
