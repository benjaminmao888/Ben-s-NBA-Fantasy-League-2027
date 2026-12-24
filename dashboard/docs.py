"""Write the store documents for the Artifact dashboard as local JSON files (for ArtifactData batch writes).

    python -m dashboard.docs --url /_blob/<id> --full   # first setup: meta, page, every dataset
    python -m dashboard.docs --url /_blob/<id>          # nightly: point every dataset at the new upload

Files land in dashboard/out/docs/; the printed JSON lists the batch writes (collection, doc_id, file_path).
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from dashboard.league import OUT_DIR

PAGE = Path(__file__).resolve().parent / "page" / "index.html"
DOCS = OUT_DIR / "docs"
SCHEDULE = "每天太平洋时间晚上 10:15 由 Mac 上的定时任务重新生成并上传"
DATASETS = {
    "meta": ("总览", "排名、积分、当日变化、出场次数进度和更新时间。"),
    "standings": ("积分榜", "11 队当前 Roto 积分、排名、当日变化和出场次数。"),
    "history": ("每日积分走势", "每队每天结束后的总积分和排名，从 ESPN 每日阵容倒推。"),
    "categories": ("分项明细", "8 个分项里每队的数值、积分、场均排名和近 10 天排名。"),
    "per_game": ("场均排行榜", "11 队每个分项的场均（每场球员出场）数值和排名，按场均排名折算的 Roto 积分。"),
    "trend": ("分项趋势", "我的每个分项赛季场均排名和近 10 天排名。"),
    "players": ("我的球员价值", "16 人加权价值、场均数据和各分项 z 值。"),
    "injuries": ("伤病", "我的伤病球员、伤情和接下来的比赛。"),
    "matchups": ("30 队防守与节奏", "NBA 官方数据：节奏、防守效率和放给对手的各项数据。"),
    "pregame": ("明日阵容建议", "下一个比赛日每名球员的对手、对阵评级和首发建议。"),
    "watch": ("明日分项机会", "每个分项离上一名的差距和明日首发的预计贡献。"),
    "rivals": ("明日各队人数", "下一个比赛日各队有比赛的健康球员数和预计积分变化。"),
    "post_teams": ("当日各队", "刚结束的比赛日各队积分变化和数据。"),
    "post_cats": ("当日我的分项", "刚结束的比赛日我的每个分项积分变化、被谁超过。"),
    "post_players": ("当日我的球员", "刚结束的比赛日我的每名球员的数据，首发和板凳分开。"),
    "commentary": ("Claude 点评", "每晚由 Claude 根据当天数据写的赛前、赛后点评。"),
}


def write(name: str, doc: dict) -> str:
    DOCS.mkdir(parents=True, exist_ok=True)
    p = DOCS / f"{name}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False))
    return str(p)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", required=True, help="/_blob/<id> of the uploaded dashboard.json")
    ap.add_argument("--full", action="store_true", help="also write meta, the page and complete dataset docs")
    args = ap.parse_args()
    now = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "by": "BBT 定时任务"}
    src = {"kind": "file", "url": args.url, "name": "dashboard.json", "format": "json"}
    writes = []
    if args.full:
        writes.append({"op": "set", "collection": "dash", "doc_id": "meta",
                       "file_path": write("dash_meta", {"title": "BBT 战情室", "lang": "zh-CN"})})
        writes.append({"op": "set", "collection": "files", "doc_id": "index.html",
                       "file_path": write("files_index", {"text": PAGE.read_text()})})
    for ds, (title, desc) in DATASETS.items():
        if args.full:
            doc = {"title": title, "description": desc, "source": src, "updated": now,
                   "schedule": SCHEDULE, "staleAfterHours": 30}
            writes.append({"op": "set", "collection": "datasets", "doc_id": ds, "file_path": write(f"ds_{ds}", doc)})
        else:
            doc = {"source": {"url": args.url}, "updated": now}
            writes.append({"op": "update", "collection": "datasets", "doc_id": ds, "file_path": write(f"upd_{ds}", doc)})
    print(json.dumps(writes, ensure_ascii=False))


if __name__ == "__main__":
    main()
