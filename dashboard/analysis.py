"""Pure-ish analysis for the dashboard: history, categories, player values, matchups, pre/post-game."""

from __future__ import annotations

import logging
import os
import statistics as st
from datetime import date, datetime, timedelta
from typing import Any

from app.config import settings
from app.data import fantasy, managers
from dashboard import league as L

log = logging.getLogger(__name__)

MY_TEAM = os.environ.get("DASHBOARD_TEAM", "BBT")
COUNTING = [("PTS", "0"), ("REB", "6"), ("AST", "3"), ("STL", "2"), ("BLK", "1"), ("3PM", "17")]
CATS = COUNTING + [("FG%", "19"), ("FT%", "20")]
# Category weights for this team's targets (chase 3PM / AST / STL, don't chase REB / BLK).
W = {"3PM": 1.5, "AST": 1.3, "STL": 1.3, "PTS": 1.0, "FG": 1.0, "FT": 1.0, "REB": 0.7, "BLK": 0.6}
ESPN_AVG = {"PTS": "PTS", "REB": "REB", "AST": "AST", "STL": "STL", "BLK": "BLK", "3PM": "3PM",
            "FGM": "FGM", "FGA": "FGA", "FTM": "FTM", "FTA": "FTA"}
SID = {"PTS": "0", "REB": "6", "AST": "3", "STL": "2", "BLK": "1", "3PM": "17",
       "FGM": "13", "FGA": "14", "FTM": "15", "FTA": "16"}
LINEUP_SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UT", "UT", "UT"]
CORE_SIZE = 10
RECENT_DAYS = 10
DTD = {"DAY_TO_DAY", "QUESTIONABLE", "DOUBTFUL", "PROBABLE"}


# ---------------------------------------------------------------- helpers

def with_pct(v: dict[str, float]) -> dict[str, float]:
    v = dict(v)
    for pct, (made, att) in fantasy.PCT_PARTS.items():
        if v.get(att):
            v[pct] = v[made] / v[att]
        elif pct in ("19", "20"):
            v[pct] = 0.0
    return v


def points(values: dict[str, dict[str, float]], cats: list[dict]) -> dict[str, dict[str, float]]:
    return fantasy.category_points(values, cats)


def ranks(total: dict[str, float]) -> dict[str, int]:
    return {t: 1 + sum(o > p for o in total.values()) for t, p in total.items()}


def r1(x: float) -> float:
    return round(x, 1)


def fmt_pct(x: float) -> str:
    return f"{x:.4f}".lstrip("0") if x < 1 else f"{x:.3f}"


# ---------------------------------------------------------------- history

def build_history(raw: dict, upto: int) -> tuple[dict[int, dict[str, dict[str, float]]], dict[int, dict]]:
    """(period -> team id -> cumulative stats after that period, period -> that day's lineup stats).

    Anchored on ESPN's settled totals (valuesByStat, through the period before ESPN's current one) and
    walked backwards with each day's lineup stats, so the latest days are exact; periods after the
    settled one add the live lineup stats."""
    espn_period = raw["scoringPeriodId"]
    settled = espn_period - 1
    anchor = {str(t["id"]): {k: float(t["valuesByStat"].get(k, 0)) for k in L.STAT_KEYS if k != "40"}
              for t in raw["teams"]}
    days = {p: L.day_stats(p, settled) for p in range(1, max(upto, settled) + 1)}
    hist: dict[int, dict[str, dict[str, float]]] = {settled: anchor}
    for p in range(settled - 1, 0, -1):
        hist[p] = {tid: {k: v - days[p + 1][tid]["active"].get(k, 0) for k, v in hist[p + 1][tid].items()}
                   for tid in anchor}
    for p in range(settled + 1, upto + 1):
        hist[p] = {tid: {k: v + days[p][tid]["active"].get(k, 0) for k, v in hist[p - 1][tid].items()}
                   for tid in anchor}
    hist[0] = {tid: {k: 0.0 for k in anchor[tid]} for tid in anchor}
    return {p: {tid: with_pct(v) for tid, v in h.items()} for p, h in hist.items() if p <= upto}, days


# ---------------------------------------------------------------- player values

def _avg(p, key: str):
    s = p.stats.get(key) or {}
    return (s.get("avg") or {}), ((s.get("total") or {}).get("GP") or 0)


def blend(p) -> tuple[dict[str, float], float]:
    """50% season average + 50% last-15 average (season only if fewer than 3 recent games)."""
    y = settings.espn_season_year
    vs, gs = _avg(p, f"{y}_total")
    v15, g15 = _avg(p, f"{y}_last_15")
    if g15 >= 3:
        return {k: 0.5 * vs.get(k, 0) + 0.5 * v15.get(k, 0) for k in set(vs) | set(v15)}, gs
    return dict(vs), gs


def player_values(lg) -> dict[str, dict[str, Any]]:
    """name -> per-game z-scores vs every rostered player (GP >= 3), weighted value and raw sum."""
    allp = [(t.team_abbrev, p) for t in lg.teams for p in t.roster]
    y = settings.espn_season_year
    base = [a for _, p in allp for a, g in [_avg(p, f"{y}_total")] if g >= 3]
    lfg = sum(r.get("FGM", 0) for r in base) / max(1e-9, sum(r.get("FGA", 0) for r in base))
    lft = sum(r.get("FTM", 0) for r in base) / max(1e-9, sum(r.get("FTA", 0) for r in base))

    def feats(b):
        f = {c: b.get(c, 0) for c, _ in COUNTING}
        f["FG"] = b.get("FGM", 0) - lfg * b.get("FGA", 0)
        f["FT"] = b.get("FTM", 0) - lft * b.get("FTA", 0)
        return f

    F = [feats(r) for r in base]
    mu = {k: st.mean(x[k] for x in F) for k in F[0]}
    sd = {k: (st.pstdev(x[k] for x in F) or 1.0) for k in F[0]}
    out = {}
    for abbrev, p in allp:
        b, gp = blend(p)
        z = {k: (feats(b)[k] - mu[k]) / sd[k] for k in mu} if gp >= 3 else None
        out[p.name] = {
            "team": abbrev, "p": p, "b": b, "gp": gp, "z": z,
            "w": sum(W[k] * z[k] for k in z) if z else None,
            "raw": sum(z.values()) if z else None,
        }
    out["__norm__"] = {"mu": mu, "sd": sd, "lfg": lfg, "lft": lft}
    return out


def game_score(stats: dict[str, float], norm: dict) -> float:
    """One game's contribution in the team's weighted z units (ESPN stat ids in `stats`)."""
    g = {c: stats.get(sid, 0) for c, sid in COUNTING}
    g["FG"] = stats.get("13", 0) - norm["lfg"] * stats.get("14", 0)
    g["FT"] = stats.get("15", 0) - norm["lft"] * stats.get("16", 0)
    return sum(W[k] * (g[k] - norm["mu"][k]) / norm["sd"][k] for k in g)


# ---------------------------------------------------------------- matchups

ESPN_TO_NBA = {"PHO": "PHX", "GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA",
               "WSH": "WAS", "BRK": "BKN"}
ALLOWED = {"PTS": "OPP_PTS", "REB": "OPP_REB", "AST": "OPP_AST", "STL": "OPP_STL",
           "BLK": "OPP_BLK", "3PM": "OPP_FG3M", "FG": "OPP_FG_PCT", "FT": "OPP_FT_PCT"}


def matchup_table(season: str) -> dict[str, dict[str, Any]]:
    """NBA abbrev -> pace, defensive rating, opponent stats allowed, their z-scores and ranks."""
    from nba_api.stats.endpoints import leaguedashteamstats as lds
    from nba_api.stats.static import teams as static_teams

    from app.data.nba import _retry

    def fetch(measure):
        return _retry(lambda: lds.LeagueDashTeamStats(
            season=season, measure_type_detailed_defense=measure, per_mode_detailed="PerGame",
            timeout=30).get_data_frames()[0], f"球队{measure}数据")

    opp, adv = fetch("Opponent"), fetch("Advanced")
    abbr = {t["id"]: t["abbreviation"] for t in static_teams.get_teams()}
    rows = {}
    adv_by = {r["TEAM_ID"]: r for _, r in adv.iterrows()}
    for _, r in opp.iterrows():
        a = adv_by.get(r["TEAM_ID"], {})
        rows[abbr.get(r["TEAM_ID"], r["TEAM_NAME"])] = {
            "team": r["TEAM_NAME"], "gp": int(r["GP"]), "pace": float(a.get("PACE", 0)),
            "def_rating": float(a.get("DEF_RATING", 0)),
            **{k: float(r[v]) for k, v in ALLOWED.items() if v in r},
        }
    keys = ["pace", "def_rating", *[k for k in ALLOWED if any(k in x for x in rows.values())]]
    for k in keys:
        vals = [x[k] for x in rows.values()]
        m, s = st.mean(vals), st.pstdev(vals) or 1.0
        order = sorted(rows, key=lambda t: -rows[t][k])  # 1 = most allowed / fastest / worst defense
        for t, x in rows.items():
            x.setdefault("z", {})[k] = (x[k] - m) / s
            x.setdefault("rank", {})[k] = order.index(t) + 1
    return rows


def matchup_for(info: dict, opp: dict | None) -> tuple[float | None, str]:
    """Score > 0 means an easier game for this player's categories."""
    if not opp or not info.get("z"):
        return None, "未知"
    key = {k: max(0.0, W[k] * info["z"][k]) for k in info["z"] if k in opp["z"]}
    tot = sum(key.values())
    fit = sum(v * opp["z"][k] for k, v in key.items()) / tot if tot else 0.0
    score = 0.35 * opp["z"]["def_rating"] + 0.25 * opp["z"]["pace"] + 0.4 * fit
    grade = "好" if score >= 0.4 else "难" if score <= -0.4 else "一般"
    return round(score, 2), grade


# ---------------------------------------------------------------- lineup slots

def assign_slots(players: list[dict]) -> dict[str, str]:
    """Place players (in priority order) into the 10 active slots; returns name -> slot name.
    Augmenting-path matching, so a later player can push an earlier one to another eligible slot."""
    owner: dict[int, str] = {}
    elig = {x["name"]: set(x["eligible"]) for x in players}

    def place(name, seen):
        for i, s in enumerate(LINEUP_SLOTS):
            if s in elig[name] and i not in seen:
                seen.add(i)
                if i not in owner or place(owner[i], seen):
                    owner[i] = name
                    return True
        return False

    for x in players:
        place(x["name"], set())
    return {n: LINEUP_SLOTS[i] for i, n in owner.items()}


def tip_times(dt: datetime | None) -> tuple[str, str]:
    if not isinstance(dt, datetime):
        return "", ""
    aware = dt.astimezone()  # naive local -> aware local
    return aware.astimezone(L.ET).strftime("%H:%M"), aware.strftime("%H:%M")
