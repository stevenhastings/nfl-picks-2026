// Builds dist/index.html (the interactive page), dist/picks.csv and dist/picks.md
// from the JSON files in data/. Run with: npm run build
const fs = require("fs");
const path = require("path");
const { ROOT, load, consensus, average, closest } = require("./lib");

const { analysts, weeks, games, diffs } = load();
const names = analysts.map((a) => a.name);
const DIST = path.join(ROOT, "dist");
fs.mkdirSync(DIST, { recursive: true });

// --- 1. HTML page -------------------------------------------------------------
// The page script expects W[week] = {dates, lock, recs, g:[game rows]} where each
// row is [day, time, away, home, venue, spread, ou, picks[], writeup, neutral, final].
const W = {};
for (const [wk, w] of Object.entries(weeks)) {
  W[wk] = {
    dates: w.dates,
    lock: w.linesLocked,
    recs: w.nflComRecordsEnteringWeek,
    g: games
      .filter((g) => String(g.week) === wk)
      .map((g) => [
        g.day, g.time, g.away, g.home, g.venue, g.spread, g.overUnder,
        names.map((n) => g.picks[n]),
        g.articleWriteup, g.neutralSite ? 1 : 0,
        g.final ? [g.final.away, g.final.home].concat(g.final.ot ? [1] : []) : null,
      ]),
  };
}
const dataJs =
  `const ANALYSTS=${JSON.stringify(analysts)};\n` +
  `const W=${JSON.stringify(W)};\n` +
  `const DIFFS=${JSON.stringify(diffs)};\n`;
const template = fs.readFileSync(path.join(ROOT, "src", "template.html"), "utf8");
if (!template.includes("/*DATA*/")) throw new Error("src/template.html is missing the /*DATA*/ placeholder");
fs.writeFileSync(path.join(DIST, "index.html"), template.replace("/*DATA*/", dataJs));

// --- 2. CSV -------------------------------------------------------------------
const f1 = (x) => (x == null ? "" : x.toFixed(1));
const csvCell = (v) => (/[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
const header = [
  "Week", "Day", "Time ET", "Away", "Home", "Venue", "Spread", "O/U",
  ...names.flatMap((n) => [`${n} pick`, `${n} score`]),
  "Consensus", "Consensus votes", "Avg pred away", "Avg pred home",
  "Final away", "Final home", "OT", "Closest prediction", "Closest miss (pts)",
];
const rows = [header];
for (const g of games) {
  const c = consensus(g), av = average(g), cl = closest(g);
  rows.push([
    g.week, g.day, g.time, g.away, g.home, g.venue, g.spread, g.overUnder,
    ...names.flatMap((n) => g.picks[n].split(" ")),
    c.team, `${c.votes}-${c.of - c.votes}`,
    av.n >= 3 ? f1(av.away) : "", av.n >= 3 ? f1(av.home) : "",
    g.final ? g.final.away : "", g.final ? g.final.home : "", g.final && g.final.ot ? "OT" : "",
    cl ? cl.names.map((x) => x.name).join(" / ") : "", cl ? cl.miss : "",
  ]);
}
fs.writeFileSync(path.join(DIST, "picks.csv"), rows.map((r) => r.map(csvCell).join(",")).join("\n") + "\n");

// --- 3. Markdown --------------------------------------------------------------
let md = "# NFL.com Game Picks — 2026 season\n\n";
md += "Picked scores are winner first. Avg predicted and Final are away – home.\n";
for (const wk of Object.keys(weeks)) {
  md += `\n## Week ${wk} (${weeks[wk].dates})\n\n| When | Matchup | Line | ${names.join(" | ")} | Consensus | Avg predicted | Final | Closest |\n`;
  md += `|---|---|---|${names.map(() => "---").join("|")}|---|---|---|---|\n`;
  for (const g of games.filter((x) => String(x.week) === wk)) {
    const c = consensus(g), av = average(g), cl = closest(g);
    const fin = g.final ? `${g.away} ${g.final.away} – ${g.home} ${g.final.home}${g.final.ot ? " (OT)" : ""}` : "Not played";
    const close = cl ? cl.names.map((x) => x.name + (x.right ? "" : " (wrong winner)")).join(" / ") + ` (off by ${cl.miss})` : "—";
    md += `| ${g.day} ${g.time} | ${g.away} ${g.neutralSite ? "vs." : "@"} ${g.home} | ${g.spread}, O/U ${g.overUnder} | ${names.map((n) => g.picks[n]).join(" | ")} | ${c.team} ${c.votes}-${c.of - c.votes} | ${g.away} ${f1(av.away)} – ${g.home} ${f1(av.home)} | ${fin} | ${close} |\n`;
  }
}
fs.writeFileSync(path.join(DIST, "picks.md"), md);

console.log(`Built ${games.length} games x ${names.length} analysts -> dist/index.html, dist/picks.csv, dist/picks.md`);
