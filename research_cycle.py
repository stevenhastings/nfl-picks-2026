"""Cloud research cycle using the existing forecast database."""
import argparse, hashlib, json, sqlite3, html
from pathlib import Path
import platform_core as core

RULES={"shrink_10":0.9,"shrink_20":0.8}
def initialize(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS research_sources(hash TEXT PRIMARY KEY, url TEXT, received TEXT, body BLOB);
    CREATE TABLE IF NOT EXISTS research_cycles(id INTEGER PRIMARY KEY, received TEXT, report TEXT);
    CREATE TABLE IF NOT EXISTS research_challengers(name TEXT PRIMARY KEY, registered TEXT, factor REAL);
    CREATE TABLE IF NOT EXISTS research_predictions(name TEXT, snapshot_id TEXT, game_id TEXT, probability REAL, PRIMARY KEY(name,snapshot_id,game_id));
    CREATE TABLE IF NOT EXISTS research_observations(id TEXT PRIMARY KEY, game_id TEXT, url TEXT, published TEXT, received TEXT, category TEXT, fact TEXT);
    """)
    for name,factor in RULES.items():
        c.execute("INSERT OR IGNORE INTO research_challengers VALUES(?,?,?)",(name,core.iso_utc(core.utc_now()),factor))
    c.commit()

def register_forecasts(c, snapshot):
    for row in snapshot["games"]:
        for name,factor in RULES.items():
            c.execute("INSERT OR IGNORE INTO research_predictions VALUES(?,?,?,?)",
                      (name,snapshot["snapshot_id"],row["game_id"],.5+factor*(row["home_win_probability"]-.5)))
    c.commit()

def compare(c):
    rows=c.execute("""SELECT p.name,p.probability,f.home_win_probability,g.final_home,g.final_away,g.game_id,s.created_at
      FROM research_predictions p JOIN forecast_games f ON f.snapshot_id=p.snapshot_id AND f.game_id=p.game_id
      JOIN forecast_snapshots s ON s.snapshot_id=p.snapshot_id JOIN games g ON g.game_id=p.game_id
      JOIN research_challengers h ON h.name=p.name
      WHERE s.created_at>=h.registered AND s.created_at<g.kickoff_utc AND g.final_home != g.final_away
      ORDER BY s.created_at,p.snapshot_id""").fetchall()
    latest={(r["name"],r["game_id"]):r for r in rows}
    out={}
    for name in RULES:
        matched=[r for (n,_),r in latest.items() if n==name]
        y=lambda r:int(r["final_home"]>r["final_away"])
        out[name]={"champion":core.metrics((r["home_win_probability"],y(r)) for r in matched),
                   "challenger":core.metrics((r["probability"],y(r)) for r in matched),
                   "status":"testing; no automatic promotion"}
    return out

def archive(c,path,url):
    body=path.read_bytes()
    c.execute("INSERT OR IGNORE INTO research_sources VALUES(?,?,?,?)",(hashlib.sha256(body).hexdigest(),url,core.iso_utc(core.utc_now()),body))
    c.commit()

def ingest(c,path):
    for row in json.loads(path.read_text(encoding="utf-8")):
        received=core.utc_now()
        published=core.parse_aware_datetime(row["published"],"published")
        if published>received or not row["url"].startswith("https://"):raise ValueError("Invalid observation provenance")
        if not c.execute("SELECT 1 FROM games WHERE game_id=?",(row["game_id"],)).fetchone():raise ValueError("Unknown game")
        key=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
        c.execute("INSERT OR IGNORE INTO research_observations VALUES(?,?,?,?,?,?,?)",
            (key,row["game_id"],row["url"],core.iso_utc(published),core.iso_utc(received),row["category"],row["fact"]))
    c.commit()

def dashboard(report,path):
    path.parent.mkdir(parents=True,exist_ok=True)
    esc=lambda v:html.escape(str(v))
    rows=[]
    for name,m in report["challengers"].items():
        a,b=m["champion"],m["challenger"]
        rows.append(f"<tr><td>{esc(name)}</td><td>{a['games']}</td><td>{a['brier']}</td><td>{b['brier']}</td></tr>")
    path.write_text("""<!doctype html><meta charset=utf-8><title>NFL Intelligence Lab</title>
<style>body{font:16px system-ui;background:#101827;color:#eef3fa;max-width:1000px;margin:40px auto;padding:20px}table{border-collapse:collapse;width:100%}td,th{padding:14px;border-bottom:1px solid #475569;text-align:left}pre{white-space:pre-wrap;background:#1e293b;padding:20px}</style>
<h1>NFL Intelligence Lab</h1><p>Matched, prospectively recorded challenger performance. Lower Brier is better.</p>
<table><tr><th>Challenger</th><th>Games</th><th>Champion Brier</th><th>Challenger Brier</th></tr>"""+ "".join(rows)+"</table><h2>Latest cycle</h2><pre>"+esc(json.dumps({k:v for k,v in report.items() if k!="forecast"},indent=2))+"</pre>",encoding="utf-8")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,default=Path("research-state/picks.sqlite"))
    p.add_argument("--offline",action="store_true")
    p.add_argument("--observations",type=Path)
    p.add_argument("--output",type=Path,default=Path("dist/research.html"))
    a=p.parse_args()
    cfg=core.load_config()
    with core.initialize_database(a.db) as c:
        initialize(c)
        bundled=core.DATA_DIR/"nflverse_games.csv"
        archive(c,bundled,"bundled schedule (not a fresh capture)")
        report={"received":core.iso_utc(core.utc_now()),"refresh":"offline","forecast":None}
        source=a.db.parent/"schedule.csv"
        if not a.offline:
            try:
                count,warnings=core.download_schedule(cfg["schedule_url"],source)
                games,_=core.read_schedule(source)
                archive(c,source,cfg["schedule_url"])
                core.sync_games(c,games)
                report["refresh"]={"games":count,"warnings":warnings}
            except (OSError,ValueError,RuntimeError) as e:
                report["refresh"]="FAILED: "+str(e)
        elif not c.execute("SELECT 1 FROM games LIMIT 1").fetchone():
            games,_=core.read_schedule(bundled);core.sync_games(c,games)
        if a.observations:ingest(c,a.observations)
        if isinstance(report["refresh"],dict):
            week=core.earliest_upcoming_week(c,cfg["season"])
            if week:
                report["forecast"]=core.make_forecast(c,cfg["season"],week,cfg)
                register_forecasts(c,report["forecast"])
        report["evaluation"]=core.evaluate(c)
        report["evaluation"].pop("forecast_games",None)
        report["challengers"]=compare(c)
        report["observations"]=c.execute("SELECT count(*) FROM research_observations").fetchone()[0]
        c.execute("INSERT INTO research_cycles(received,report) VALUES(?,?)",(report["received"],json.dumps(report)))
    a.db.parent.mkdir(exist_ok=True,parents=True)
    (a.db.parent/"latest.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    dashboard(report,a.output)
    print(json.dumps(report,indent=2))

if __name__=="__main__":main()
