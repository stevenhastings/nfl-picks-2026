// Sanity checks for the data in data/. Run with: npm run check
// Exits with code 1 if any error is found; warnings are printed but don't fail.
const fs = require("fs");
const path = require("path");
const { DATA, load, parsePick, winner } = require("./lib");

const { analysts, weeks, games } = load();
const names = analysts.map((a) => a.name);
const errors = [], warnings = [];
const key = (g) => `Wk ${g.week} ${g.away}@${g.home}`;

// 1. Every game has a well-formed pick from every analyst.
const PICK = /^[A-Z]{2,3} (\d+-\d+|\?)$/;
for (const g of games) {
  for (const n of names) {
    const p = g.picks[n];
    if (p === undefined) errors.push(`${key(g)}: no pick for ${n}`);
    else if (!PICK.test(p)) errors.push(`${key(g)}: bad pick for ${n}: "${p}"`);
    else {
      const { team, known, w, l } = parsePick(p);
      if (team !== g.away && team !== g.home && team !== "TIE") errors.push(`${key(g)}: ${n} picked ${team}, not in this game`);
      if (known && team !== "TIE" && w < l) errors.push(`${key(g)}: ${n}'s score ${p} lists the loser first`);
      if (team === "TIE" && w !== l) errors.push(`${key(g)}: ${n}'s TIE pick has unequal scores`);
      if (!known) warnings.push(`${key(g)}: ${n}'s predicted score is unknown`);
    }
  }
  if (g.final && g.final.away === g.final.home) warnings.push(`${key(g)}: final is a tie`);
}

// 2. No duplicate games.
const seen = new Set();
for (const g of games) { const k = key(g); if (seen.has(k)) errors.push(`${k}: duplicate game`); seen.add(k); }

// 3. Video board picks match the raw transcription in data/video_picks.txt.
const raw = {};
for (const line of fs.readFileSync(path.join(DATA, "video_picks.txt"), "utf8").split("\n")) {
  const m = line.match(/^(\d):(\w+)-(\w+) \| (.*)$/);
  if (!m) continue;
  const picks = {};
  m[4].split(";").forEach((s) => { const [n, t, sc] = s.trim().split(" "); picks[n] = `${t} ${sc}`; });
  raw[`${m[1]}:${m[2]}-${m[3]}`] = picks;
}
for (const g of games) {
  const r = raw[`${g.week}:${g.away}-${g.home}`];
  if (!r) { errors.push(`${key(g)}: missing from video_picks.txt`); continue; }
  for (const a of analysts.filter((a) => a.source === "video"))
    if (r[a.name] !== g.picks[a.name]) errors.push(`${key(g)}: ${a.name} is "${g.picks[a.name]}" in games.json but "${r[a.name]}" in video_picks.txt`);
}

// 4. Article analysts' weekly wins match the season records NFL.com prints each week.
const wks = Object.keys(weeks).map(Number).sort((a, b) => a - b);
for (let i = 0; i < wks.length - 1; i++) {
  const wk = wks[i], next = weeks[wks[i + 1]].nflComRecordsEnteringWeek, cur = weeks[wk].nflComRecordsEnteringWeek;
  for (const a of analysts.filter((a) => a.source === "article")) {
    if (!cur[a.name] || !next[a.name]) continue;
    const published = Number(next[a.name].split("-")[0]) - Number(cur[a.name].split("-")[0]);
    const computed = games.filter((g) => g.week === wk && g.final && parsePick(g.picks[a.name]).team === winner(g)).length;
    if (published !== computed) warnings.push(`Wk ${wk}: ${a.name} has ${computed} wins from the picks and finals, NFL.com's records imply ${published}`);
  }
}

warnings.forEach((w) => console.log("warning:", w));
errors.forEach((e) => console.log("ERROR:", e));
console.log(`\n${games.length} games, ${names.length} analysts: ${errors.length} errors, ${warnings.length} warnings`);
process.exit(errors.length ? 1 : 0);
