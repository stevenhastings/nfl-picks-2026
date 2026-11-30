#!/usr/bin/env python3
"""NFL Prediction Lab engine — the math behind the skill.

Standard library only. Commands:

  python lab.py implied --spread -3.5
      Home win probability implied by a home spread (negative = home favored).

  python lab.py implied --ml-home -150 --ml-away 130
      Home win probability from moneylines, with the vig removed.

  python lab.py grade predictions_log.csv
      Fills pick_correct, brier, ats_result, total_result and beat_closing_line
      for every row that has final scores. Writes the file in place
      (a .bak copy is kept).

  python lab.py calibrate predictions_log.csv [--season 2026]
      Prints the Calibration section (record, Brier vs market, buckets,
      weekly trend, principle hit rates) as markdown for the ledger.
"""
import argparse
import csv
import math
import shutil
import sys
from collections import defaultdict

# Standard deviation of NFL final margin around the closing spread (~13–14 pts).
MARGIN_SD = 13.5


def norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def spread_to_home_prob(spread_home):
    """spread_home: home team's line, e.g. -3.5 means home favored by 3.5."""
    return norm_cdf(-float(spread_home) / MARGIN_SD)


def ml_to_raw(ml):
    ml = float(ml)
    return -ml / (-ml + 100) if ml < 0 else 100 / (ml + 100)


def moneylines_to_home_prob(ml_home, ml_away):
    h, a = ml_to_raw(ml_home), ml_to_raw(ml_away)
    return h / (h + a)


def f(row, key):
    v = (row.get(key) or "").strip()
    if v == "":
        return None
    try:
        return float(v.rstrip("%")) / (100 if v.endswith("%") else 1)
    except ValueError:
        return None


def prob(row, key):
    """Accepts 0.62, 62, or 62%."""
    v = f(row, key)
    if v is None:
        return None
    return v / 100 if v > 1 else v


def parse_spread_call(call, home, away):
    """'KC -3.5' -> (team, line). Returns (None, None) if unparseable."""
    parts = (call or "").strip().rsplit(" ", 1)
    if len(parts) != 2:
        return None, None
    try:
        return parts[0].strip(), float(parts[1])
    except ValueError:
        return None, None


def grade_row(r):
    away_s, home_s = f(r, "final_away_score"), f(r, "final_home_score")
    if away_s is None or home_s is None:
        return False
    home, away = r["home_team"].strip(), r["away_team"].strip()
    margin = home_s - away_s  # home perspective
    pick = (r.get("our_pick") or "").strip()
    p = prob(r, "our_win_prob")

    # Straight up
    if margin == 0:
        r["pick_correct"] = "push"
        outcome_for_pick = 0.5
    else:
        winner = home if margin > 0 else away
        r["pick_correct"] = "1" if pick == winner else "0"
        outcome_for_pick = 1.0 if pick == winner else 0.0
    if p is not None:
        r["brier"] = f"{(p - outcome_for_pick) ** 2:.4f}"

    # Against the spread (uses our spread call)
    team, line = parse_spread_call(r.get("our_spread_call"), home, away)
    if team in (home, away):
        team_margin = margin if team == home else -margin
        cover = team_margin + line
        r["ats_result"] = "push" if cover == 0 else ("W" if cover > 0 else "L")

    # Totals
    call = (r.get("our_total_call") or "").strip().lower()
    mt = f(r, "market_total")
    if mt is not None and call:
        tot = home_s + away_s
        if tot == mt:
            r["total_result"] = "push"
        elif call.startswith("o"):
            r["total_result"] = "W" if tot > mt else "L"
        elif call.startswith("u"):
            r["total_result"] = "W" if tot < mt else "L"

    # Closing line value: did the market move toward our side?
    ms, cs = f(r, "market_spread_home"), f(r, "closing_spread_home")
    if ms is not None and cs is not None and team in (home, away):
        moved_toward_home = cs < ms  # home line got more negative
        if cs == ms:
            r["beat_closing_line"] = "even"
        else:
            r["beat_closing_line"] = "1" if (team == home) == moved_toward_home else "0"
    return True


def load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames, list(reader)


def cmd_grade(a):
    fields, rows = load(a.log)
    n = sum(grade_row(r) for r in rows)
    shutil.copy(a.log, a.log + ".bak")
    with open(a.log, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"Graded {n} of {len(rows)} rows. Backup: {a.log}.bak")


def rec(results):
    w = results.count("W") + results.count("1")
    l = results.count("L") + results.count("0")
    p = results.count("push")
    return f"{w}–{l}" + (f"–{p}" if p else "")


def cmd_calibrate(a):
    _, rows = load(a.log)
    rows = [r for r in rows if r.get("pick_correct")]
    if a.season:
        rows = [r for r in rows if r.get("season", "").strip() == str(a.season)]
    if a.exclude_late:
        rows = [r for r in rows if not (r.get("late_flag") or "").strip()]
    if not rows:
        print("No graded rows yet. Run `grade` first.")
        return

    ours, mkt = [], []
    buckets = defaultdict(lambda: [0, 0.0])
    weekly = defaultdict(lambda: {"su": [], "ats": [], "b": [], "mb": []})
    principles = defaultdict(list)

    for r in rows:
        p = prob(r, "our_win_prob")
        hit = r["pick_correct"]
        o = 0.5 if hit == "push" else float(hit)
        wk = weekly[r.get("week", "?")]
        wk["su"].append(hit)
        if r.get("ats_result"):
            wk["ats"].append(r["ats_result"])
        if p is not None:
            b = (p - o) ** 2
            ours.append(b)
            wk["b"].append(b)
            lo = min(int(p * 10), 9) * 10
            buckets[lo][0] += 1
            buckets[lo][1] += o
        mi = prob(r, "market_implied_home_win")
        hs, as_ = f(r, "final_home_score"), f(r, "final_away_score")
        if mi is not None and hs is not None and hs != as_:
            mb = (mi - (1.0 if hs > as_ else 0.0)) ** 2
            mkt.append(mb)
            wk["mb"].append(mb)
        for pid in (r.get("principles_used") or "").replace(";", ",").split(","):
            if pid.strip():
                principles[pid.strip()].append(hit)

    avg = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    su = [r["pick_correct"] for r in rows]
    ats = [r["ats_result"] for r in rows if r.get("ats_result")]
    tot = [r["total_result"] for r in rows if r.get("total_result")]

    print("## Calibration\n")
    print(f"**Season record:** Straight up {rec(su)} | Against spread {rec(ats)} | Totals {rec(tot)}\n")
    ob, mb = avg(ours), avg(mkt)
    diff = ob - mb
    verdict = "beating the market" if diff < 0 else "behind the market"
    print(f"**Brier score (lower is better):** Ours {ob:.3f} ({len(ours)} games) | "
          f"Market {mb:.3f} ({len(mkt)} games) | Difference {diff:+.3f} → {verdict}\n")
    print("| Our win prob | Games | Actual win % | Read |\n|---|---|---|---|")
    for lo in sorted(buckets):
        n, wins = buckets[lo]
        act = wins / n
        mid = (lo + 5) / 100
        read = "small sample" if n < 10 else (
            "overconfident" if act < mid - 0.07 else
            "underconfident" if act > mid + 0.07 else "well calibrated")
        print(f"| {lo}–{lo + 10}% | {n} | {act:.0%} | {read} |")

    print("\n**Weekly trend:**\n\n| Week | SU | ATS | Our Brier | Market Brier |\n|---|---|---|---|---|")
    key = lambda w: (0, int(w)) if str(w).isdigit() else (1, str(w))
    for w in sorted(weekly, key=key):
        d = weekly[w]
        print(f"| {w} | {rec(d['su'])} | {rec(d['ats'])} | {avg(d['b']):.3f} | {avg(d['mb']):.3f} |")

    if principles:
        print("\n**Principles cited (straight-up record when used):**\n")
        print("| ID | Games | Record |\n|---|---|---|")
        for pid in sorted(principles):
            print(f"| {pid} | {len(principles[pid])} | {rec(principles[pid])} |")


def cmd_implied(a):
    if a.spread is not None:
        p = spread_to_home_prob(a.spread)
    elif a.ml_home is not None and a.ml_away is not None:
        p = moneylines_to_home_prob(a.ml_home, a.ml_away)
    else:
        sys.exit("Give --spread, or both --ml-home and --ml-away.")
    print(f"Implied home win probability: {p:.1%}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("implied")
    i.add_argument("--spread", type=float)
    i.add_argument("--ml-home", type=float)
    i.add_argument("--ml-away", type=float)
    i.set_defaults(fn=cmd_implied)
    g = sub.add_parser("grade")
    g.add_argument("log")
    g.set_defaults(fn=cmd_grade)
    c = sub.add_parser("calibrate")
    c.add_argument("log")
    c.add_argument("--season")
    c.add_argument("--exclude-late", action="store_true")
    c.set_defaults(fn=cmd_calibrate)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
