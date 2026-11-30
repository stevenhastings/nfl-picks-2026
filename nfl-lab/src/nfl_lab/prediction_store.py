"""Frozen prediction, market quote, and grading records."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS market_quotes (
    quote_id VARCHAR PRIMARY KEY, game_id VARCHAR NOT NULL, quoted_at TIMESTAMPTZ NOT NULL,
    collected_at TIMESTAMPTZ NOT NULL, source VARCHAR NOT NULL,
    spread DOUBLE, total DOUBLE, home_moneyline INTEGER, away_moneyline INTEGER,
    CHECK (quoted_at <= collected_at)
);
CREATE TABLE IF NOT EXISTS predictions (
    prediction_id VARCHAR PRIMARY KEY, game_id VARCHAR NOT NULL, season INTEGER NOT NULL,
    week INTEGER NOT NULL, home_team VARCHAR NOT NULL, away_team VARCHAR NOT NULL,
    kickoff TIMESTAMPTZ NOT NULL, frozen_at TIMESTAMPTZ NOT NULL,
    model_id VARCHAR NOT NULL, model_version VARCHAR NOT NULL,
    home_win_probability DOUBLE NOT NULL CHECK (home_win_probability BETWEEN 0 AND 1),
    projected_margin DOUBLE, projected_total DOUBLE, spread_call VARCHAR, total_call VARCHAR,
    freeze_spread DOUBLE, freeze_total DOUBLE, freeze_home_moneyline INTEGER, freeze_away_moneyline INTEGER,
    market_quote_id VARCHAR, feature_cutoff TIMESTAMPTZ NOT NULL,
    inputs_hash VARCHAR NOT NULL, inputs_json JSON NOT NULL,
    is_late BOOLEAN NOT NULL, official_slot INTEGER CHECK (official_slot IS NULL OR official_slot=1),
    CHECK (is_late = (frozen_at >= kickoff)),
    CHECK (is_late = (official_slot IS NULL)),
    CHECK (feature_cutoff <= frozen_at AND feature_cutoff <= kickoff),
    UNIQUE (game_id, model_id, official_slot)
);
CREATE TABLE IF NOT EXISTS prediction_grades (
    prediction_id VARCHAR NOT NULL, result_run_id VARCHAR NOT NULL,
    closing_run_id VARCHAR NOT NULL, graded_at TIMESTAMPTZ NOT NULL,
    home_score INTEGER NOT NULL, away_score INTEGER NOT NULL,
    actual_home_win INTEGER, correct INTEGER, brier DOUBLE, log_loss DOUBLE,
    ats VARCHAR, totals VARCHAR, spread_clv DOUBLE, total_clv DOUBLE,
    closing_spread DOUBLE, closing_total DOUBLE, closing_market_probability DOUBLE,
    PRIMARY KEY (prediction_id, result_run_id, closing_run_id)
);
"""


def initialize(db):
    db.execute(SCHEMA)
