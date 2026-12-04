#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot from /input/<id>.in, writes {"ranked": [...]} to
/output/<id>.out. Python 3.13 stdlib only, deterministic, no network,
well under the 2 s cap (~0.1 s on the practice snapshots).

Method — additive log-score, re-authored from the concept:
  * Per game, all features are computed from the daily series AFTER
    spike cleaning: in an established game (released > 14 days ago)
    any day above 5x the median nonzero day is a one-day spike and is
    replaced by that median day before scoring. (A spike that then
    decays over several days is the same phenomenon: every day above
    the threshold is replaced, so the fading tail cannot inflate the
    trend either.)
  * Log-slope growth: least squares on log(daily+1) over the NONZERO
    days only, so a new launch's pre-release zeros cannot inflate its
    slope. Clamped to [-0.05, 0.30]: beyond that the fit is launch
    ramp or noise, not a sustainable rate.
  * Recent pace: median of the last 3 days (log scale).
  * 14-day volume (log scale).
  * Favorite share and session quality (staying power).
  * Recent consistency: momentum, the log ratio of the last-3-day
    median to the previous-3-day median, clamped to [-1, 1]. A fresh
    launch with no earlier days gets +0.5 (still rising).
  * Week shape sets the list. Empty when the platform median slope
    is below -0.010 and established-game drift is below 1.0 (a
    no-breakout week). 10 picks in viral weeks (established drift
    >= 1.2). Otherwise 6 picks, except quiet weeks (median eligible
    slope below 0.02, where only 2-4 games break out): 4 picks,
    because the score's denominator is max(picks, breakouts), so a
    6-pick list makes the 0.6 bar mathematically unreachable in a
    2-breakout week while a 4-pick list keeps it reachable.

Established-game drift is the ratio of established games' total
daily visits over the last 3 days to their total over the first 3.
"""

import json
import math
import os
import sys

ELIGIBLE_MAX = 25000
FORECAST_DAYS = 30

# Score weights (tuned on the 12 public practice snapshots; see README).
W_SLOPE = 5.0
W_PACE = 0.7
W_MOMENTUM = 1.0
W_FAV = 10.0
W_SESSION = 0.05
W_VOLUME = 0.5
SLOPE_MIN = -0.05
SLOPE_MAX = 0.30
SPIKE_FACTOR = 5.0


def median(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return float(s[mid])
    return (s[mid - 1] + s[mid]) / 2.0


def log_slope(vals):
    """Least-squares slope of log(v+1) against day index."""
    n = len(vals)
    if n < 2:
        return 0.0
    lg = [math.log(v + 1) for v in vals]
    mx = (n - 1) / 2.0
    my = sum(lg) / n
    den = sum((i - mx) ** 2 for i in range(n))
    if den == 0:
        return 0.0
    return sum((i - mx) * (y - my) for i, y in enumerate(lg)) / den


def clean_spike(daily, age):
    """Replace one-day spikes in an established game by the median day."""
    d = list(daily)
    if age <= 14:
        return d
    nonzero = [x for x in d if x > 0]
    if len(nonzero) < 5:
        return d
    med = median(nonzero)
    if med <= 0:
        return d
    limit = SPIKE_FACTOR * med
    return [int(round(med)) if x > limit else x for x in d]


def game_score(game):
    daily = clean_spike(game["daily_visits"], game["days_since_release"])
    nonzero = [x for x in daily if x > 0]
    slope = log_slope(nonzero)
    slope = max(SLOPE_MIN, min(SLOPE_MAX, slope))
    pace = median(daily[-3:])
    vol14 = sum(daily)
    visits = game["visits"]
    fav = game["favorites"] / visits if visits > 0 else 0.0
    sess = float(game["avg_session_min"])

    prev = median(daily[-6:-3]) if len(daily) >= 6 else 0.0
    if prev > 0:
        momentum = math.log((pace + 1.0) / (prev + 1.0))
        momentum = max(-1.0, min(1.0, momentum))
    elif pace > 0:
        momentum = 0.5  # fresh launch, still rising
    else:
        momentum = 0.0

    score = W_SLOPE * slope
    score += W_PACE * math.log(pace + 1.0)
    score += W_MOMENTUM * momentum
    score += W_FAV * fav
    score += W_SESSION * (sess - 13.0)
    score += W_VOLUME * math.log(max(vol14, 1))
    return score


def week_shape(games):
    """Return (is_empty, n_picks) for the snapshot's week kind."""
    elig = [g for g in games if g["visits"] < ELIGIBLE_MAX]
    est = [g for g in games if g["visits"] >= ELIGIBLE_MAX]
    med_slope_all = median([log_slope(g["daily_visits"]) for g in games])
    med_slope_elig = median([log_slope(g["daily_visits"]) for g in elig])
    if est:
        first3 = sum(sum(g["daily_visits"][:3]) for g in est)
        last3 = sum(sum(g["daily_visits"][-3:]) for g in est)
        drift = last3 / first3 if first3 > 0 else 1.0
    else:
        drift = 1.0
    if med_slope_all < -0.010 and drift < 1.0:
        return True, 0
    if drift >= 1.2:
        return False, 10
    if med_slope_elig < 0.02:
        return False, 4
    return False, 6


def rank(snapshot):
    games = snapshot["games"]
    is_empty, n_picks = week_shape(games)
    if is_empty:
        return []
    scored = []
    for g in games:
        if g["visits"] >= ELIGIBLE_MAX:
            continue
        scored.append((game_score(g), g["id"]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [gid for _, gid in scored[:n_picks]]


def main(argv):
    if len(argv) >= 3:
        in_path, out_path = argv[1], argv[2]
    else:
        in_dir = "/input"
        out_dir = "/output"
        ins = sorted(f for f in os.listdir(in_dir) if f.endswith(".in"))
        if not ins:
            raise SystemExit("no .in file in /input")
        name = ins[0]
        in_path = os.path.join(in_dir, name)
        out_path = os.path.join(out_dir, name[:-3] + ".out")
        os.makedirs(out_dir, exist_ok=True)
    with open(in_path, "r", encoding="utf-8") as fh:
        snapshot = json.load(fh)
    ranked = rank(snapshot)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"ranked": ranked}, fh)
        fh.write("\n")


if __name__ == "__main__":
    main(sys.argv)
