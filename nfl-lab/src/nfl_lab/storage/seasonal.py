"""DuckDB projections for seasonal feeds with stable keys across source schemas."""

COMMON_STATS = """
    season INTEGER NOT NULL, week INTEGER NOT NULL, game_id VARCHAR NOT NULL,
    team VARCHAR NOT NULL, opponent_team VARCHAR, season_type VARCHAR,
    passing_yards INTEGER, rushing_yards INTEGER, passing_epa DOUBLE, rushing_epa DOUBLE
"""
SCHEMAS = {
    "team_stats": COMMON_STATS,
    "player_stats": COMMON_STATS + ", player_id VARCHAR, player_name VARCHAR, position VARCHAR",
    "injuries": """season INTEGER NOT NULL, week INTEGER NOT NULL, team VARCHAR NOT NULL,
        game_type VARCHAR, player_id VARCHAR, player_name VARCHAR, position VARCHAR,
        report_primary_injury VARCHAR, report_status VARCHAR, practice_status VARCHAR""",
    "rosters": """season INTEGER NOT NULL, week INTEGER NOT NULL, team VARCHAR NOT NULL,
        game_type VARCHAR, player_id VARCHAR, player_name VARCHAR, position VARCHAR, status VARCHAR""",
    "depth_charts": """season INTEGER NOT NULL, week INTEGER, team VARCHAR NOT NULL,
        game_type VARCHAR, player_id VARCHAR, player_name VARCHAR, position VARCHAR,
        formation VARCHAR, depth_rank INTEGER, chart_at TIMESTAMPTZ""",
}

STATS = """season, week, game_id, team, opponent_team, season_type,
    passing_yards, rushing_yards, passing_epa, rushing_epa"""

# Source identifiers are namespaced only when the primary GSIS identifier is absent.
PLAYER_ID = """coalesce(nullif(gsis_id::VARCHAR, ''),
    'espn:' || nullif(espn_id::VARCHAR, ''), 'sportradar:' || nullif(sportradar_id::VARCHAR, ''))"""
PROJECTIONS = {
    "team_stats": STATS,
    "player_stats": STATS + ", player_id, player_display_name, position",
    "injuries": """season, week, team, game_type, gsis_id, full_name, position,
        report_primary_injury, report_status, practice_status""",
    "rosters": f"season, week, team, game_type, {PLAYER_ID}, full_name, position, status",
}


def publication_column(collector, columns):
    candidate = {"injuries": "date_modified", "depth_charts": "dt"}.get(collector)
    return candidate if candidate in columns else None


def projection(collector, columns):
    if collector != "depth_charts":
        return PROJECTIONS[collector]
    if "chart_at" in columns:
        return """source_season, NULL, team, NULL,
            coalesce(nullif(gsis_id, ''), 'espn:' || nullif(espn_id, '')),
            player_name, pos_abb, pos_grp, pos_rank, chart_at"""
    return """season, week, club_code, game_type, gsis_id, full_name,
        depth_position, formation, try_cast(depth_team AS INTEGER), NULL"""
