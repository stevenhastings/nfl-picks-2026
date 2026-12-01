"""Queue a human-reviewed follow-up from settled weekly forecast errors."""

import json

from ..collectors.common import utc_now
from .ledger import initialize


def propose_from_grades(db, season, week):
    if season == 2025 or season < 2018:
        return False
    row = db.execute("""
        WITH latest AS (
            SELECT p.home_team,p.away_team,p.home_win_probability,p.freeze_spread,
                p.projected_margin,p.kickoff,g.brier,g.actual_home_win,g.closing_market_probability
            FROM predictions p JOIN prediction_grades g USING (prediction_id)
            WHERE p.official_slot=1 AND p.model_id='elo' AND p.season=? AND p.week=?
            QUALIFY row_number() OVER (
                PARTITION BY p.prediction_id ORDER BY g.graded_at DESC,g.result_run_id DESC,g.closing_run_id DESC
            )=1
        ), paired AS (
            SELECT *, brier - pow(closing_market_probability-actual_home_win,2) AS market_gap
            FROM latest WHERE actual_home_win IS NOT NULL AND closing_market_probability IS NOT NULL
        ), slices AS (
            SELECT 'confidence' AS dimension,
                CASE WHEN abs(home_win_probability-0.5) >= 0.2 THEN 'high' ELSE 'lower' END AS segment,
                market_gap FROM paired
            UNION ALL
            SELECT 'team',home_team,market_gap FROM paired
            UNION ALL
            SELECT 'team',away_team,market_gap FROM paired
            UNION ALL
            SELECT 'situation',
                CASE WHEN projected_margin*freeze_spread < 0 THEN 'market disagrees' ELSE 'market agrees' END,
                market_gap FROM paired WHERE freeze_spread IS NOT NULL
        ), weekly AS (
            SELECT dimension,segment,count(*) games,avg(market_gap) gap FROM slices GROUP BY ALL
        )
        SELECT dimension,segment,games,gap FROM weekly
        WHERE games >= 4 AND gap > 0.04
        ORDER BY gap DESC, dimension, segment LIMIT 1
    """, [season, week]).fetchone()
    if row is None:
        return False
    dimension, segment, games, gap = row
    now = utc_now()
    initialize(db)
    db.execute("""
        INSERT INTO hypotheses VALUES (?, ?, ?, 'weekly forecast errors', 'proposed', ?, ?, ?)
        ON CONFLICT (hypothesis_id) DO NOTHING
    """, [f"PROPOSAL-{season}-{week:02d}", f"Elo may need recalibration for {dimension}: {segment}.",
          "Review the segment and seek a larger public pregame sample before authorizing a test.",
          json.dumps({"season": season, "week": week, "paired_games": games, "brier_gap_vs_market": gap}),
          now, now])
    return True
