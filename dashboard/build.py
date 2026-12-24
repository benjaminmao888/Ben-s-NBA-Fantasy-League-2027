"""Build the dashboard data: `python -m dashboard.build` writes dashboard/out/dashboard.json + digest.md.

Run nightly (~22:15 Pacific): the day just played becomes the post-game review (live lineup stats,
the same way ESPN's live standings count them) and the next game day becomes the pre-game plan.
`python -m dashboard.build --merge` folds dashboard/out/commentary.json (written by Claude) into
dashboard.json before upload.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta
from typing import Any

from app.data import fantasy, injuries, managers
from app.data.nba import DataError, get_scoreboard, season_for
from dashboard import analysis as A
from dashboard import league as L

log = logging.getLogger("dashboard")
OUT = L.OUT_DIR / "dashboard.json"
DIGEST = L.OUT_DIR / "digest.md"
COMMENTARY = L.OUT_DIR / "commentary.json"


def build() -> dict[str, Any]:
    lg, raw = L.league(), L.raw_standings()
    cats = fantasy.scoring_categories(raw)
    espn_period = raw["scoringPeriodId"]
    final_period = lg.settings.__dict__.get("final_scoring_period") or 174
    dates = L.period_dates()
    now = L.now_et()

    # Which day is next to play, and which day was just played.
    target_date = now.date() if now.hour < 18 else now.date() + timedelta(days=1)
    pre_p = L.period_for(target_date, dates)
    post_p = min(pre_p - 1, espn_period)
    hist, days = A.build_history(raw, post_p)

    teams = {str(t["id"]): t for t in raw["teams"]}
    abbrev = {tid: t["abbrev"] for tid, t in teams.items()}
    mgr = managers.load()
    who = {tid: mgr.get(abbrev[tid]) or t.get("name", abbrev[tid]) for tid, t in teams.items()}
    me = next(tid for tid, a in abbrev.items() if a == A.MY_TEAM)
    gp_cap = fantasy.games_played_limit(raw) or 820

    pts = {p: A.points(hist[p], cats) for p in hist}
    tot = {p: {tid: sum(c.values()) for tid, c in pts[p].items()} for p in pts}
    now_v, now_pts, now_tot = hist[post_p], pts[post_p], tot[post_p]
    prev_tot = tot.get(post_p - 1, now_tot)
    rk, prev_rk = A.ranks(now_tot), A.ranks(prev_tot)

    # ------------------------------------------------ standings + history
    standings = sorted([{
        "rank": rk[tid], "prev_rank": prev_rk[tid], "team": abbrev[tid], "manager": who[tid],
        "points": A.r1(now_tot[tid]), "change": A.r1(now_tot[tid] - prev_tot[tid]),
        "gp": int(now_v[tid]["42"]), "games_left": gp_cap - int(now_v[tid]["42"]),
        "is_me": tid == me,
    } for tid in teams], key=lambda r: (r["rank"], r["team"]))
    history = []
    for p in sorted(x for x in hist if x >= 1):
        r = A.ranks(tot[p])
        for tid in teams:
            history.append({"period": p, "date": L.date_for(p, dates).isoformat(), "team": abbrev[tid],
                            "manager": who[tid], "points": A.r1(tot[p][tid]), "rank": r[tid],
                            "is_me": tid == me})

    # ------------------------------------------------ categories
    recent_from = hist.get(post_p - A.RECENT_DAYS, hist[0])
    recent = {tid: A.with_pct({k: now_v[tid][k] - recent_from[tid].get(k, 0) for k in L.STAT_KEYS if k != "40"})
              for tid in teams}

    def per_game(v, sid):
        if sid in ("19", "20"):
            return v.get(sid, 0)
        return v.get(sid, 0) / v["42"] if v.get("42") else 0

    categories, gaps, trend = [], [], []
    pg_board = {tid: {"team": abbrev[tid], "manager": who[tid], "gp": int(now_v[tid]["42"]),
                      "pg_points": 0.0, "recent_points": 0.0, "is_me": tid == me} for tid in teams}
    for c, sid in A.CATS:
        pg = {tid: per_game(now_v[tid], sid) for tid in teams}
        rc = {tid: per_game(recent[tid], sid) for tid in teams}
        pg_rank, rc_rank = A.ranks(pg), A.ranks(rc)
        for tid in teams:
            pg_board[tid][c] = round(pg[tid], 4)
            pg_board[tid][c + "_rank"] = pg_rank[tid]
            pg_board[tid]["pg_points"] += len(teams) + 1 - pg_rank[tid]
            pg_board[tid]["recent_points"] += len(teams) + 1 - rc_rank[tid]
        val_rank = A.ranks({tid: now_v[tid].get(sid, 0) for tid in teams})
        for tid in teams:
            categories.append({
                "cat": c, "team": abbrev[tid], "manager": who[tid], "value": round(now_v[tid].get(sid, 0), 4),
                "points": now_pts[tid][c], "rank": val_rank[tid],
                "per_game": round(pg[tid], 4), "per_game_rank": pg_rank[tid],
                "recent": round(rc[tid], 4), "recent_rank": rc_rank[tid], "is_me": tid == me,
            })
        mine = now_v[me].get(sid, 0)
        above = [(now_v[t].get(sid, 0), t) for t in teams if now_v[t].get(sid, 0) > mine]
        below = [(now_v[t].get(sid, 0), t) for t in teams if now_v[t].get(sid, 0) < mine]
        up, dn = (min(above) if above else None), (max(below) if below else None)
        gaps.append({
            "cat": c, "value": round(mine, 4), "points": now_pts[me][c],
            "up_manager": who[up[1]] if up else None, "gap_up": round(up[0] - mine, 4) if up else None,
            "down_manager": who[dn[1]] if dn else None, "gap_down": round(mine - dn[0], 4) if dn else None,
        })
        trend.append({"cat": c, "points": now_pts[me][c], "per_game_rank": pg_rank[me],
                      "recent_rank": rc_rank[me], "per_game_points": 12 - pg_rank[me],
                      "recent_points": 12 - rc_rank[me]})

    per_game_board = sorted(pg_board.values(), key=lambda r: (-r["pg_points"], r["team"]))
    for i, r in enumerate(per_game_board):
        r["pg_rank"] = 1 + sum(1 for o in per_game_board if o["pg_points"] > r["pg_points"])
        r["pg_points"], r["recent_points"] = A.r1(r["pg_points"]), A.r1(r["recent_points"])
        r["points"] = A.r1(now_tot[next(t for t in teams if abbrev[t] == r["team"])])

    # ------------------------------------------------ players
    vals = A.player_values(lg)
    norm = vals.pop("__norm__")
    my_team = next(t for t in lg.teams if t.team_abbrev == A.MY_TEAM)
    ranked = sorted((p for p in my_team.roster if vals[p.name]["w"] is not None), key=lambda p: -vals[p.name]["w"])
    rank_of = {p.name: i + 1 for i, p in enumerate(ranked)}
    inj = {}
    try:
        inj = {i.player: i for i in injuries.get_injury_report()}
    except DataError as e:
        log.warning("injury report unavailable: %s", e)

    def remaining(p):
        return sum(1 for k in (p.schedule or {}) if int(k) >= pre_p)

    players = []
    for p in my_team.roster:
        v = vals[p.name]
        b = v["b"]
        players.append({
            "rank": rank_of.get(p.name), "name": p.name, "nba_team": p.proTeam,
            "positions": "/".join(s for s in p.eligibleSlots if s in {"PG", "SG", "SF", "PF", "C"}),
            "status": p.injuryStatus, "value": round(v["w"], 2) if v["w"] is not None else None,
            "gp": int(v["gp"]), "games_left": remaining(p),
            **{c: round(b.get(c, 0), 1) for c, _ in A.COUNTING},
            "FG%": round(b["FGM"] / b["FGA"], 3) if b.get("FGA") else None,
            "FT%": round(b["FTM"] / b["FTA"], 3) if b.get("FTA") else None,
            **{f"z_{k}": round(z, 2) for k, z in (v["z"] or {}).items()},
        })
    players.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0))

    injury_rows = []
    for p in my_team.roster:
        if p.injuryStatus == "ACTIVE":
            continue
        i = inj.get(p.name)
        nxt = sorted((int(k), g) for k, g in (p.schedule or {}).items() if int(k) >= pre_p)[:5]
        injury_rows.append({
            "name": p.name, "status": p.injuryStatus, "report_status": i.status if i else None,
            "detail": i.detail if i else None, "updated": i.updated[:10] if i else None,
            "next_games": ", ".join(f"{L.date_for(k, dates):%m/%d} vs {g['team']}" for k, g in nxt),
        })

    # ------------------------------------------------ matchups
    try:
        mt = A.matchup_table(season_for(target_date))
    except DataError as e:
        log.warning("matchup data unavailable: %s", e)
        mt = {}
    matchups = sorted([{
        "team": a, "name": x["team"], "pace": round(x["pace"], 1), "pace_rank": x["rank"]["pace"],
        "def_rating": round(x["def_rating"], 1), "def_rank": 31 - x["rank"]["def_rating"],
        **{f"opp_{k.lower()}": round(x[k], 3 if k in ("FG", "FT") else 1) for k in A.ALLOWED if k in x},
    } for a, x in mt.items()], key=lambda r: r["def_rank"])

    # ------------------------------------------------ pre-game plan for the next game day
    used = int(now_v[me]["42"])
    expected = gp_cap * post_p / final_period
    pace_diff = used - expected
    pre_rows, avail = [], []
    for p in my_team.roster:
        g = (p.schedule or {}).get(str(pre_p))
        v = vals[p.name]
        opp = A.ESPN_TO_NBA.get(g["team"], g["team"]) if g else None
        score, grade = A.matchup_for(v, mt.get(opp)) if g else (None, "")
        et, local = A.tip_times(g["date"]) if g else ("", "")
        row = {
            "name": p.name, "nba_team": p.proTeam, "rank": rank_of.get(p.name),
            "value": round(v["w"], 2) if v["w"] is not None else None, "status": p.injuryStatus,
            "injury": inj[p.name].detail if p.name in inj and p.injuryStatus != "ACTIVE" else None,
            "opp": g["team"] if g else None, "tip_et": et, "tip_local": local,
            "def_rank": (31 - mt[opp]["rank"]["def_rating"]) if opp in mt else None,
            "pace_rank": mt[opp]["rank"]["pace"] if opp in mt else None,
            "matchup": score, "grade": grade,
            "eligible": [s for s in p.eligibleSlots if s in set(A.LINEUP_SLOTS)],
        }
        pre_rows.append(row)
        if g and p.injuryStatus != "OUT":
            avail.append(row)

    core = [r for r in avail if r["rank"] and r["rank"] <= A.CORE_SIZE]
    adj = {"好": -1.5, "难": 1.5}
    fringe = sorted([r for r in avail if r not in core],
                    key=lambda r: (r["rank"] or 99) + adj.get(r["grade"], 0))
    fill = max(0, 5 - len(core))
    if pace_diff < -5:
        fill += 1
    elif pace_diff > 8:
        fill = max(0, fill - 1)
    picked, why = [], {}
    for r in fringe:
        if len(picked) < fill:
            picked.append(r)
            why[r["name"]] = f"补位：主力今天只有 {len(core)} 人有比赛"
        elif r["grade"] == "好" and (r["rank"] or 99) <= 13 and len(picked) < fill + 2 and pace_diff <= 8:
            picked.append(r)
            why[r["name"]] = f"对阵好（对手防守第 {r['def_rank']}、节奏第 {r['pace_rank']}）"
    order = sorted(core, key=lambda r: r["rank"]) + picked
    slots = A.assign_slots(order)
    for r in pre_rows:
        n = r["name"]
        if not r["opp"]:
            r["decision"], r["reason"] = "无比赛", ""
        elif r["status"] == "OUT":
            r["decision"], r["reason"] = "伤缺", r["injury"] or "伤病缺阵"
        elif n in slots:
            r["decision"], r["slot"] = "首发", slots[n]
            r["reason"] = "主力" if r in core else why.get(n, "")
        elif r in order:
            r["decision"], r["reason"] = "替补", "位置排不下"
        else:
            r["decision"] = "替补"
            r["reason"] = "对阵难" if r["grade"] == "难" else "出场次数够用，留给主力"
        if r["status"] in A.DTD and r["opp"]:
            r["reason"] = (r["reason"] + "；" if r["reason"] else "") + "出战成疑，开赛前确认"
        r.setdefault("slot", None)
        r["eligible"] = "/".join(r["eligible"])
    # Questionable starters: the best benched players with a game are the backups if they sit.
    doubtful = [r["name"] for r in pre_rows if r["decision"] == "首发" and r["status"] in A.DTD]
    spare = [r for r in fringe if r["name"] not in slots][:len(doubtful)]
    for r in spare:
        r["decision"] = "候补"
        r["reason"] = f"若 {'、'.join(doubtful)} 有人缺阵就换上"
    slot_order = {s: i for i, s in enumerate(["PG", "SG", "SF", "PF", "C", "G", "F", "UT"])}
    dec_order = {"首发": 0, "候补": 1, "替补": 2, "伤缺": 3, "无比赛": 4}
    pre_rows.sort(key=lambda r: (dec_order[r["decision"]], slot_order.get(r["slot"], 9), r["rank"] or 99))

    # Projected change for tomorrow: my recommended starters vs each rival's healthy top players with games.
    def adds_for(names):
        a = {k: 0.0 for k in L.STAT_KEYS if k != "40"}
        for n in names:
            b = vals[n]["b"]
            for c, sid in A.SID.items():
                a[sid] += b.get(c, 0)
            a["42"] += 1
        return a

    proj, rivals = {}, []
    for t in lg.teams:
        tid = str(t.team_id)
        if tid == me:
            names = list(slots)
        else:
            cand = [p.name for p in t.roster if (p.schedule or {}).get(str(pre_p)) and p.injuryStatus != "OUT"
                    and vals[p.name]["raw"] is not None]
            names = sorted(cand, key=lambda n: -vals[n]["raw"])[:10]
        a = adds_for(names)
        proj[tid] = A.with_pct({k: now_v[tid][k] + a.get(k, 0) for k in now_v[tid] if k not in ("19", "20")})
        rivals.append({"team": abbrev[tid], "manager": who[tid], "players": len(names), "is_me": tid == me})
    proj_pts = A.points(proj, cats)
    for r in rivals:
        tid = next(t for t in teams if abbrev[t] == r["team"])
        r["projected_change"] = A.r1(sum(proj_pts[tid].values()) - now_tot[tid])
    rivals.sort(key=lambda r: -r["players"])
    watch = []
    for g in gaps:
        sid = dict(A.CATS)[g["cat"]]
        add = proj[me][sid] - now_v[me][sid]
        watch.append({**g, "my_add": round(add, 4), "projected_points": proj_pts[me][g["cat"]],
                      "projected_change": proj_pts[me][g["cat"]] - now_pts[me][g["cat"]]})

    # ------------------------------------------------ post-game review of the day just played
    before_v, before_pts = hist.get(post_p - 1, hist[0]), pts.get(post_p - 1, pts[0])
    b_rank = A.ranks(prev_tot)
    post_teams = []
    for tid in teams:
        d = days[post_p][tid]["active"]
        post_teams.append({
            "team": abbrev[tid], "manager": who[tid], "before": A.r1(prev_tot[tid]), "after": A.r1(now_tot[tid]),
            "change": A.r1(now_tot[tid] - prev_tot[tid]), "rank_before": b_rank[tid], "rank_after": rk[tid],
            "gp": int(d["42"]), **{c: int(d[sid]) for c, sid in A.COUNTING},
            "fg": f"{int(d['13'])}/{int(d['14'])}", "ft": f"{int(d['15'])}/{int(d['16'])}", "is_me": tid == me,
        })
    post_teams.sort(key=lambda r: -r["change"])
    post_cats = []
    for c, sid in A.CATS:
        sign = lambda v: v[sid]
        mine_b, mine_a = before_v[me][sid], now_v[me][sid]
        passed_by = [who[t] for t in teams if t != me and sign(before_v[t]) <= mine_b and sign(now_v[t]) > mine_a]
        passed = [who[t] for t in teams if t != me and sign(before_v[t]) >= mine_b and sign(now_v[t]) < mine_a]
        post_cats.append({
            "cat": c, "before": round(mine_b, 4), "after": round(mine_a, 4), "day": round(mine_a - mine_b, 4),
            "points_before": before_pts[me][c], "points_after": now_pts[me][c],
            "change": now_pts[me][c] - before_pts[me][c],
            "passed_by": "、".join(passed_by), "passed": "、".join(passed),
        })
    post_players = []
    for x in days[post_p][me]["players"]:
        s = x["stats"]
        if not s.get("40") and not s.get("14") and not s.get("0"):
            continue
        post_players.append({
            "name": x["name"], "slot": L.SLOT_NAMES.get(x["slot"], str(x["slot"])),
            "active": x["slot"] not in L.BENCH, "min": int(s["40"]),
            **{c: int(s[sid]) for c, sid in A.COUNTING},
            "fg": f"{int(s['13'])}/{int(s['14'])}", "ft": f"{int(s['15'])}/{int(s['16'])}",
            "score": round(A.game_score(s, norm), 2),
        })
    post_players.sort(key=lambda r: (not r["active"], -r["score"]))
    bench = [r for r in post_players if not r["active"]]

    unfinished = []
    try:
        for g in get_scoreboard(L.date_for(post_p, dates).isoformat()):
            if g.status != "final":
                unfinished.append(f"{g.away.abbr} @ {g.home.abbr}")
    except Exception as e:  # scoreboard is a nice-to-have
        log.warning("scoreboard unavailable: %s", e)

    # ------------------------------------------------ meta
    my_row = next(r for r in standings if r["is_me"])
    above = next((r for r in standings if r["rank"] == my_row["rank"] - 1), None)
    meta = [
        {"key": "generated_at", "label": "更新时间", "value": now.strftime("%Y-%m-%d %H:%M ET")},
        {"key": "post_date", "label": "复盘日期", "value": L.date_for(post_p, dates).isoformat()},
        {"key": "pre_date", "label": "赛前日期", "value": target_date.isoformat()},
        {"key": "rank", "label": "排名", "value": my_row["rank"]},
        {"key": "points", "label": "积分", "value": my_row["points"]},
        {"key": "change", "label": "当日变化", "value": my_row["change"]},
        {"key": "gap_above", "label": "离上一名", "value": A.r1(above["points"] - my_row["points"]) if above else 0},
        {"key": "above_manager", "label": "上一名", "value": above["manager"] if above else ""},
        {"key": "gp_used", "label": "已用出场", "value": used},
        {"key": "gp_expected", "label": "按进度应用", "value": round(expected, 1)},
        {"key": "gp_cap", "label": "出场上限", "value": gp_cap},
        {"key": "gp_pace", "label": "出场进度差", "value": round(pace_diff, 1)},
        {"key": "starters", "label": "明日首发人数", "value": len(slots)},
        {"key": "bench_points", "label": "板凳浪费得分", "value": sum(r["PTS"] for r in bench)},
        {"key": "unfinished", "label": "未结束比赛", "value": "、".join(unfinished)},
        {"key": "status", "label": "状态", "value": "ok"},
    ]

    return {
        "meta": meta, "standings": standings, "history": history, "categories": categories,
        "gaps": gaps, "trend": trend, "per_game": per_game_board, "players": players, "injuries": injury_rows, "matchups": matchups,
        "pregame": pre_rows, "watch": watch, "rivals": rivals,
        "post_teams": post_teams, "post_cats": post_cats, "post_players": post_players,
        "commentary": [],
    }


def digest(d: dict[str, Any]) -> str:
    """Compact facts for Claude to write the commentary from (Chinese)."""
    m = {r["key"]: r["value"] for r in d["meta"]}
    lines = [f"# 数据摘要 {m['generated_at']}",
             f"复盘日 {m['post_date']}，赛前日 {m['pre_date']}。我排第 {m['rank']}，{m['points']} 分（当日 {m['change']:+}），"
             f"离上一名 {m['above_manager']} 差 {m['gap_above']}。出场 {m['gp_used']}/{m['gp_cap']}，进度差 {m['gp_pace']:+}。"]
    if m["unfinished"]:
        lines.append(f"注意：还有比赛没打完：{m['unfinished']}")
    lines.append("\n## 积分榜\n" + "\n".join(
        f"{r['rank']}. {r['manager']} {r['points']} ({r['change']:+})" for r in d["standings"]))
    lines.append("\n## 复盘：我的分项变化\n" + "\n".join(
        f"{r['cat']}: {r['points_before']}→{r['points_after']} 当日+{r['day']} 被超:{r['passed_by'] or '-'} 超过:{r['passed'] or '-'}"
        for r in d["post_cats"]))
    lines.append("\n## 复盘：我的球员（首发在前）\n" + "\n".join(
        f"{'首发' if r['active'] else '板凳'} {r['name']} {r['PTS']}分{r['REB']}板{r['AST']}助{r['STL']}断{r['BLK']}帽{r['3PM']}三分 "
        f"FG {r['fg']} FT {r['ft']} 贡献{r['score']:+}" for r in d["post_players"]))
    lines.append("\n## 复盘：各队当日\n" + "\n".join(
        f"{r['manager']} {r['change']:+} 上场{r['gp']} {r['PTS']}分" for r in d["post_teams"]))
    lines.append("\n## 分项差距（现在）\n" + "\n".join(
        f"{r['cat']} {r['value']} 积分{r['points']} 上:{r['up_manager']} 差{r['gap_up']} 下:{r['down_manager']} 领先{r['gap_down']}"
        f" 明日预计+{r['my_add']} → {r['projected_points']}分" for r in d["watch"]))
    lines.append("\n## 明日阵容建议\n" + "\n".join(
        f"{r['decision']} {r['slot'] or ''} {r['name']} vs {r['opp'] or '-'} {r['tip_et']}ET 对阵{r['grade']} "
        f"顺位{r['rank']} {r['reason']}" for r in d["pregame"]))
    lines.append("\n## 明日各队有比赛人数和预计变化\n" + "\n".join(
        f"{r['manager']} {r['players']}人 预计{r['projected_change']:+}" for r in d["rivals"]))
    lines.append("\n## 伤病\n" + "\n".join(
        f"{r['name']} {r['status']} {r['detail'] or ''} 下几场:{r['next_games']}" for r in d["injuries"]))
    return "\n".join(lines) + "\n"


def merge() -> None:
    d = json.loads(OUT.read_text())
    rows = json.loads(COMMENTARY.read_text()) if COMMENTARY.exists() else []
    d["commentary"] = [{"section": r["section"], "title": r.get("title", ""), "text": r["text"]} for r in rows]
    OUT.write_text(json.dumps(d, ensure_ascii=False))
    print(f"merged {len(rows)} commentary rows into {OUT}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--merge", action="store_true", help="merge commentary.json into dashboard.json")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if args.merge:
        merge()
        return 0
    L.OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        d = build()
    except DataError as e:
        print(f"BUILD FAILED: {e}", file=sys.stderr)
        return 2
    OUT.write_text(json.dumps(d, ensure_ascii=False))
    DIGEST.write_text(digest(d))
    COMMENTARY.unlink(missing_ok=True)
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB) and {DIGEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
