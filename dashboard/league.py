"""League access for the dashboard: daily lineup stats per scoring period, cached on disk."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.data import fantasy

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
OUT_DIR = Path(__file__).resolve().parent / "out"
CACHE_DIR = OUT_DIR / "cache"

# ESPN stat ids kept per day: PTS BLK STL AST REB 3PM FGM FGA FTM FTA MIN GP
STAT_KEYS = ["0", "1", "2", "3", "6", "17", "13", "14", "15", "16", "40", "42"]
DAY_SPLIT = 5  # statSplitTypeId for one scoring period's actual stats
BENCH = fantasy.BENCH_SLOTS  # BE, IR
SLOT_NAMES = {0: "PG", 1: "SG", 2: "SF", 3: "PF", 4: "C", 5: "G", 6: "F", 11: "UT", 12: "BE", 13: "IR"}


def league():
    return fantasy._league()


def raw_standings() -> dict:
    return fantasy._raw_standings()


def _day_from_roster_json(data: dict, period: int) -> dict[str, Any]:
    """team id -> {active: {stat: total of players in active slots}, players: [lines incl. bench]}."""
    out: dict[str, Any] = {}
    for t in data.get("teams", []):
        active = {k: 0.0 for k in STAT_KEYS}
        players = []
        for e in (t.get("roster") or {}).get("entries", []):
            p = e.get("playerPoolEntry", {}).get("player", {})
            for s in p.get("stats", []):
                if (s.get("scoringPeriodId") == period and s.get("statSourceId") == 0
                        and s.get("statSplitTypeId") == DAY_SPLIT):
                    st = {k: float(s.get("stats", {}).get(k, 0)) for k in STAT_KEYS}
                    slot = e.get("lineupSlotId")
                    players.append({"id": p.get("id"), "name": p.get("fullName", ""), "slot": slot, "stats": st})
                    if slot not in BENCH:
                        for k in STAT_KEYS:
                            active[k] += st[k]
        out[str(t["id"])] = {"active": active, "players": players}
    return out


def day_stats(period: int, settled_through: int) -> dict[str, Any]:
    """Lineup stats of one scoring period. Settled periods are cached; the live one is always refetched."""
    path = CACHE_DIR / f"day_{period}.json"
    if period <= settled_through and path.exists():
        return json.loads(path.read_text())
    data = league().espn_request.league_get(params={"view": ["mRoster"], "scoringPeriodId": period})
    day = _day_from_roster_json(data, period)
    if period <= settled_through:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(day))
    return day


def period_dates() -> dict[int, date]:
    """scoring period -> ET game date, read from the schedules of every rostered player."""
    out: dict[int, date] = {}
    for t in league().teams:
        for p in t.roster:
            for k, g in (getattr(p, "schedule", None) or {}).items():
                d = g.get("date")
                if isinstance(d, datetime) and int(k) not in out:
                    out[int(k)] = d.astimezone(ET).date()  # naive local time -> ET date
    return out


def period_for(d: date, dates: dict[int, date]) -> int:
    """Scoring periods are consecutive days; anchor on the nearest known period."""
    k, known = min(dates.items(), key=lambda kv: abs((kv[1] - d).days))
    return k + (d - known).days


def date_for(period: int, dates: dict[int, date]) -> date:
    if period in dates:
        return dates[period]
    k, known = min(dates.items(), key=lambda kv: abs(kv[0] - period))
    return known + timedelta(days=period - k)


def now_et() -> datetime:
    return datetime.now(ET)
