// Shared data loading and pick math for the build and check scripts.
// Picks are stored as "TEAM W-L" (winner's score first), "TEAM ?" when the
// score is unknown, or "TIE N-N" for a predicted tie.
const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const DATA = path.join(ROOT, "data");
const readJson = (f) => JSON.parse(fs.readFileSync(path.join(DATA, f), "utf8"));

function load() {
  return {
    analysts: readJson("analysts.json"),
    weeks: readJson("weeks.json"),
    games: readJson("games.json"),
    diffs: readJson("article_vs_video.json"),
  };
}

function parsePick(pick) {
  const [team, score] = pick.split(" ");
  if (!score || score.includes("?")) return { team, known: false };
  const [w, l] = score.split("-").map(Number);
  return { team, known: true, w, l };
}

// Predicted points for each side of one game, or null if the score is unknown.
function predicted(game, pick) {
  const p = parsePick(pick);
  if (!p.known) return null;
  return p.team === game.away ? { away: p.w, home: p.l } : { away: p.l, home: p.w };
}

const winner = (g) => (g.final ? (g.final.away > g.final.home ? g.away : g.home) : null);

function consensus(g) {
  const counts = {};
  for (const pick of Object.values(g.picks)) {
    const t = parsePick(pick).team;
    counts[t] = (counts[t] || 0) + 1;
  }
  const [team, votes] = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
  return { team, votes, of: Object.keys(g.picks).length };
}

function average(g) {
  const pts = Object.values(g.picks).map((p) => predicted(g, p)).filter(Boolean);
  const mean = (k) => (pts.length ? pts.reduce((s, x) => s + x[k], 0) / pts.length : null);
  return { away: mean("away"), home: mean("home"), n: pts.length };
}

// Total points missed across both teams for every analyst with a known score.
function misses(g) {
  if (!g.final) return [];
  return Object.entries(g.picks)
    .map(([name, pick]) => {
      const p = predicted(g, pick);
      if (!p) return null;
      return { name, miss: Math.abs(p.away - g.final.away) + Math.abs(p.home - g.final.home), right: parsePick(pick).team === winner(g) };
    })
    .filter(Boolean);
}

// Closest analyst(s); needs at least 3 known scores to count.
function closest(g) {
  const m = misses(g);
  if (m.length < 3) return null;
  const best = Math.min(...m.map((x) => x.miss));
  return { miss: best, names: m.filter((x) => x.miss === best) };
}

module.exports = { ROOT, DATA, load, parsePick, predicted, winner, consensus, average, misses, closest };
