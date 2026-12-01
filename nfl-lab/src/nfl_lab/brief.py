"""Point-in-time game notes for the NFL Prediction Lab prediction framework."""

from datetime import timedelta

from .baselines import market_probability
from .collectors.common import EASTERN, utc_now
from .predict import freeze_quote, records
from .storage.market import KICKOFF

RECENT_GAMES = 8
AVAILABILITY = "greatest({a}.as_of,{a}.published_at,CASE WHEN {a}.ingest_mode='live' THEN {a}.collected_at END)"
UNITS = {
    **dict.fromkeys("QB RB FB WR TE T G C OL OT OG".split(), "Offense"),
    **dict.fromkeys("DE DT DL NT LB ILB OLB CB S FS SS DB".split(), "Defense"),
    **dict.fromkeys("K P LS".split(), "Special teams"),
}


def _time(timestamp):
    return timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")


def _value(value):
    return "unavailable" if value is None else f"{value:g}"


def _available(alias):
    return AVAILABILITY.format(a=alias)


def _latest(keys):
    return f"QUALIFY row_number() OVER (PARTITION BY {keys} ORDER BY collected_at DESC,run_id DESC)=1"


def _rows(db, sql, **values):
    return records(db.execute(sql, values))


def _prior(db, team, cutoff):
    return _rows(db, f"""
        WITH schedule AS (
            SELECT *,{_available('s')} AS schedule_at FROM schedules s
            WHERE {_available('s')} < $cutoff AND kickoff < $cutoff
            {_latest("game_id")}
        ), finals AS (
            SELECT game_id,{_available('r')} AS result_at FROM results r WHERE {_available('r')} < $cutoff
            {_latest("game_id")}
        )
        SELECT s.game_id,s.kickoff,s.home_team,s.away_team,greatest(schedule_at,result_at) AS available
        FROM schedule s JOIN finals USING (game_id)
        WHERE s.home_team=$team OR s.away_team=$team
        ORDER BY s.kickoff DESC LIMIT {RECENT_GAMES}
    """, cutoff=cutoff, team=team)


def _load_starters(db, data_dir, game_ids):
    db.execute("""
        CREATE OR REPLACE TEMP TABLE brief_starters (
            game_id VARCHAR,home_id VARCHAR,home_name VARCHAR,away_id VARCHAR,away_name VARCHAR,
            source VARCHAR, available TIMESTAMPTZ
        )
    """)
    if not game_ids:
        return
    directories = db.sql("""
        SELECT snapshot_dir FROM collection_runs WHERE collector='schedules'
          AND status IN ('succeeded','partial') AND snapshot_dir IS NOT NULL
    """).fetchall()
    paths = [str(path) for (directory,) in directories
             for path in sorted((data_dir / directory).glob("*.parquet"))]
    if not paths:
        return
    columns = db.read_parquet(paths, union_by_name=True).columns
    publication = "p.published_at" if "published_at" in columns else "NULL"
    db.execute(f"""
        INSERT INTO brief_starters
        SELECT payload->>'game_id',nullif(payload->>'home_qb_id',''),nullif(payload->>'home_qb_name',''),
            nullif(payload->>'away_qb_id',''),nullif(payload->>'away_qb_name',''),p.source,
            greatest({publication},CASE WHEN r.ingest_mode='backfill'
                 THEN least({KICKOFF} + INTERVAL '4 hours',p.collected_at) ELSE p.collected_at END)
        FROM read_parquet(?,union_by_name=true) p JOIN collection_runs r USING (run_id)
        WHERE payload->>'game_id' IN ? AND {KICKOFF} <= p.collected_at
    """, [paths, game_ids])


def _market(db, game_id, cutoff):
    quote = freeze_quote(db, game_id, cutoff)
    if not quote:
        return "- Market · UNVERIFIED. No eligible pregame quote."
    home, away = quote["home_moneyline"], quote["away_moneyline"]
    probability = market_probability(quote) if home and away else None
    spread = quote["spread"]
    line = "unavailable" if spread is None else f"{-spread:+g}"
    implied = f"{probability:.1%}" if probability is not None else "unavailable (two moneylines required)"
    return (f"- Home spread {line} · total {_value(quote['total'])} · home/away moneylines "
            f"{_value(home)}/{_value(away)} · no-vig home win {implied}. "
            f"Captured {_time(quote['collected_at'])}, quoted {_time(quote['quoted_at'])} · {quote['source']}.")


def _quarterback(db, game, team, prior, cutoff):
    depth = _rows(db, f"""
        SELECT player_id,player_name,source,{_available('d')} AS available
        FROM depth_charts d
        WHERE season=$season AND team=$team AND upper(position)='QB' AND depth_rank=1
            AND {_available('d')} < $cutoff
            AND (week=$week OR (week IS NULL AND chart_at >= $cutoff - INTERVAL '7 days' AND chart_at < $cutoff))
            AND player_name IS NOT NULL
        QUALIFY dense_rank() OVER (ORDER BY available DESC,collected_at DESC,run_id DESC)=1
        ORDER BY player_name
    """, season=game["season"], week=game["week"], team=team, cutoff=cutoff)
    last = None
    if prior:
        game_side = "home" if prior[0]["home_team"] == team else "away"
        previous = _rows(db, f"""
            SELECT {game_side}_id AS player_id,{game_side}_name AS player_name,available,source
            FROM brief_starters WHERE game_id=$game AND available < $cutoff
                AND {game_side}_name IS NOT NULL ORDER BY available DESC,player_name LIMIT 1
        """, game=prior[0]["game_id"], cutoff=cutoff)
        last = previous[0] if previous else None
    notes = [f"- **{team}**"]
    listed_names = {row["player_name"] for row in depth}
    if len(listed_names) > 1:
        notes.append(f"Likely starter UNVERIFIED. Conflicting depth-chart entries "
                     f"({', '.join(sorted(listed_names))}) as of {_time(depth[0]['available'])} · {depth[0]['source']}.")
    elif depth:
        likely = depth[0]
        notes.append(f"Likely starter {likely['player_name']} · as of {_time(likely['available'])} · {likely['source']}.")
        if last:
            same = (likely["player_id"] == last["player_id"]
                    if likely["player_id"] and last["player_id"] and ":" not in likely["player_id"]
                    else likely["player_name"].casefold() == last["player_name"].casefold())
            notes.append("No change from the last verified start." if same else "Possible QB change.")
    else:
        notes.append("Likely starter UNVERIFIED. No eligible current depth chart.")
    if last:
        notes.append(f"Last verified starter {last['player_name']} · as of {_time(last['available'])} · {last['source']}.")
    else:
        notes.append("QB change UNVERIFIED. No eligible previous starter.")
    return " ".join(notes)


def _injuries(db, game, team, cutoff):
    aliases = {"JAX": "JAC", "WAS": "WSH"}
    found = _rows(db, f"""
        SELECT player_name,player_id,position,report_status,report_primary_injury,source,
            as_of_method,{_available('i')} AS available
        FROM injuries i WHERE season=$season AND week=$week AND team IN ($team,$alternate)
            AND {_available('i')} < $cutoff AND coalesce(player_id,player_name) IS NOT NULL
        QUALIFY row_number() OVER (
            PARTITION BY coalesce(player_id,player_name)
            ORDER BY available DESC,collected_at DESC,run_id DESC
        )=1 ORDER BY position,player_name
    """, season=game["season"], week=game["week"], team=team, alternate=aliases.get(team, team), cutoff=cutoff)
    if not found:
        return [f"- **{team}** · UNVERIFIED. No eligible injury report."]
    lines = []
    for unit in ("Offense", "Defense", "Special teams", "Other"):
        reports = [row for row in found if UNITS.get((row["position"] or "").strip().upper(), "Other") == unit]
        if not reports:
            continue
        lines.append(f"- **{team} · {unit}**")
        for row in reports:
            estimated = " (estimated)" if row["as_of_method"] == "estimated" else ""
            lines.append(f"  - {row['player_name'] or row['player_id']} ({row['position'] or 'position unavailable'})"
                         f" · {row['report_status'] or 'game status unreported'}"
                         f" · {row['report_primary_injury'] or 'injury unreported'}"
                         f" · as of {_time(row['available'])}{estimated} · {row['source']}")
    return lines


def _epa(db, team, prior, cutoff):
    if not prior:
        return [f"- **{team}** · UNVERIFIED. No eligible completed games."]
    rows = _rows(db, f"""
        WITH plays AS (
            SELECT *,{_available('p')} AS available FROM play_by_play p
            WHERE game_id IN $games AND {_available('p')} < $cutoff
            {_latest("game_id,play_id")}
        ), relevant AS (
            SELECT * FROM plays WHERE play_type IN ('run','pass') AND epa IS NOT NULL AND isfinite(epa)
        )
        SELECT side,avg(epa) AS epa,count(*) AS plays,count(DISTINCT game_id) AS games,
            max(available) AS available,string_agg(DISTINCT source, ', ' ORDER BY source) AS sources
        FROM (SELECT 'Offense' AS side,* FROM relevant WHERE posteam=$team
              UNION ALL SELECT 'Defense (allowed)' AS side,* FROM relevant WHERE defteam=$team)
        GROUP BY side
    """, games=[row["game_id"] for row in prior], cutoff=cutoff, team=team)
    by_side = {row["side"]: row for row in rows}
    lines = []
    for side in ("Offense", "Defense (allowed)"):
        row = by_side.get(side)
        if row:
            lines.append(f"- **{team} · {side}** {row['epa']:+.3f} EPA/play · {row['plays']} pass/run plays "
                         f"across {row['games']} game(s) · as of {_time(row['available'])} · {row['sources']}.")
        else:
            lines.append(f"- **{team} · {side}** EPA/play UNVERIFIED.")
    return lines


def _environment(db, game, cutoff, venue):
    if (game["roof"] in {"closed", "dome"} or (venue and venue["is_dome"])):
        return "- Forecast not applicable for covered conditions."
    if game["roof"] not in {"outdoors", "open"} and (not venue or venue["roof_type"] != "outdoor"):
        return "- Forecast UNVERIFIED. Roof conditions are unavailable."
    weather = _rows(db, f"""
        SELECT temperature_f,wind_mph,weather_at,source,{_available('w')} AS available FROM weather w
        WHERE game_id=$game AND kind='forecast' AND {_available('w')} < $cutoff
            AND abs(date_diff('second',weather_at,$kickoff)) < 3600
        ORDER BY available DESC,collected_at DESC,run_id DESC LIMIT 1
    """, game=game["game_id"], cutoff=cutoff, kickoff=game["kickoff"])
    if not weather:
        return "- Outdoor forecast UNVERIFIED. No eligible archived pregame forecast."
    row = weather[0]
    return (f"- Forecast for {_time(row['weather_at'])} · {_value(row['temperature_f'])} °F, "
            f"wind {_value(row['wind_mph'])} mph · as of {_time(row['available'])} · {row['source']}.")


def write(db, data_dir, season, week, *, now=None):
    now = now or utc_now()
    games = _rows(db, f"""
        WITH latest AS (
            SELECT *,{_available('s')} AS available FROM schedules s WHERE {_available('s')} < $cutoff
            {_latest("game_id")}
        )
        SELECT * FROM latest WHERE season=$season AND week=$week ORDER BY kickoff,game_id
    """, season=season, week=week, cutoff=now)
    if not games:
        raise ValueError(f"No eligible schedule records for {season} Week {week}.")
    facts = []
    for game in games:
        cutoff = min(now, game["kickoff"]) if game["kickoff"] else now
        teams = (game["away_team"], game["home_team"])
        priors = {team: _prior(db, team, cutoff) for team in teams}
        facts.append((game, cutoff, teams, priors))
    _load_starters(db, data_dir, sorted({row["game_id"] for _, _, _, priors in facts
                                        for prior in priors.values() for row in prior[:1]}))
    lines = [f"# NFL Prediction Lab brief · {season} Week {week}", "",
             f"Prepared {_time(now)}. Use with the skill’s prediction framework and active ledger.", ""]
    for game, cutoff, teams, priors in facts:
        away, home = teams
        venues = _rows(db, f"""
            SELECT stadium,roof_type,is_dome,source,{_available('v')} AS available FROM stadiums v
            WHERE stadium_id=$venue AND {_available('v')} < $cutoff
            {_latest("stadium_id")}
        """, venue=game["stadium_id"], cutoff=cutoff)
        venue = venues[0] if venues else None
        kickoff = game["kickoff"]
        kickoff_label = kickoff.astimezone(EASTERN).strftime("%Y-%m-%d %I:%M %p %Z") if kickoff else "UNVERIFIED"
        venue_label = venue["stadium"] if venue else (game["stadium_id"] or "UNVERIFIED")
        roof = game["roof"] or (venue["roof_type"] if venue else "UNVERIFIED")
        lines.extend([f"## {away} @ {home}", "",
                      f"Kickoff {kickoff_label} · venue {venue_label} · roof {roof}.",
                      f"Schedule as of {_time(game['available'])} · {game['source']}.",
                      f"Prematch information cutoff {_time(cutoff)}."])
        if venue:
            lines.append(f"Venue catalog as of {_time(venue['available'])} · {venue['source']}.")
        lines.extend(["", "### A. Market baseline", _market(db, game["game_id"], cutoff),
                      "", "### B. Team strength"])
        for team in teams:
            lines.extend(_epa(db, team, priors[team], cutoff))
        lines.extend(["", "### C. Quarterback", *[_quarterback(db,game,team,priors[team],cutoff) for team in teams],
                      "", "### D. Availability"])
        for team in teams:
            lines.extend(_injuries(db,game,team,cutoff))
        lines.extend(["", "### F. Situation"])
        for team in teams:
            if kickoff and priors[team]:
                last = priors[team][0]
                days = (kickoff-last["kickoff"]).total_seconds() / timedelta(days=1).total_seconds()
                lines.append(f"- **{team}** {days:.1f} days between kickoffs · prior game {last['game_id']} · "
                             f"as of {_time(max(last['available'], game['available']))} · nflverse schedule and results.")
            else:
                lines.append(f"- **{team}** rest days UNVERIFIED.")
        lines.extend(["", "### G. Environment",
                      _environment(db,game,cutoff,venue) if kickoff else "- Forecast UNVERIFIED. Kickoff unavailable.", ""])
    report = data_dir.parent / "reports" / "briefs" / f"{season}_week_{week:02d}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    temporary = report.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(report)
    print(report)
