# Proposed knowledge ledger update

For approval. The canonical [knowledge ledger](../skill/templates/knowledge_ledger.md) has not been edited by this proposal.

## Proposed ACTIVE entry

**P-05, from H-01.** Use about **1.5–2 points** as the starting home-field adjustment in this Elo model. This supersedes the traditional three-point default. Set the home-field term to zero on neutral sites. Both Elo variants chose under three points in all 151 development folds. The last 2024 fold selected **40 Elo points**, equivalent to **1.54 scoreboard points** under the model’s conversion. The seasonal medians were 2.11 points in 2018–2019 and 1.54 in 2020–2024. The estimate is model-specific and may vary by team, venue, and era. Move H-01 from TESTING only after approval. [Milestone 3 fold results](milestone_3.md)

## Proposed evidence note

The QB-adjusted model improved on home-field-tuned Elo over 1,935 non-tied games. Its Brier score fell **0.00458** (95% CI for change **−0.00653 to −0.00256**) and log loss fell **0.00916** (95% CI **−0.01349 to −0.00462**). It still trailed the closing market by **0.01533** Brier and **0.03544** log loss. Add this evidence to the notes for **P-02**. The adjustment uses the last verified starter as a proxy and does not establish that all QB changes are more important than other factors. The tested model remains retired. [Milestone 3 comparison](milestone_3.md)

## Existing RETIRED entries

Confirmed eight market-family entries, **M3-b91e4304-03 through M3-b91e4304-10**. They cover the combined model and its dated-injury version, EPA, injury counts with and without estimated dates, lagged QB change, market-only recalibration, and rest. All missed the closing-market gate. Weather was unassessable without archived pregame forecasts. **H-02** on Thursday short rest against the spread and **H-03** on wind and unders remain in TESTING because their target outcomes differ from the market-residual win-probability test. [Canonical RETIRED and TESTING sections](../skill/templates/knowledge_ledger.md)
