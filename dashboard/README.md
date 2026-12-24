# BBT 战情室（fantasy dashboard）

只给自己队（默认 `BBT`，可用 `.env` 里的 `DASHBOARD_TEAM` 改）做分析的看板，和 `app/` 里的群聊 bot 分开，只复用 `app/data` 的 ESPN / 伤病数据代码。

## 运行

```bash
.venv/bin/python -m dashboard.build          # 拉 ESPN 实时数据 → dashboard/out/dashboard.json + digest.md
.venv/bin/python -m dashboard.build --merge  # 把 dashboard/out/commentary.json（点评）并进 dashboard.json
.venv/bin/python -m dashboard.docs --url /_blob/<asset id> [--full]  # 生成看板数据集文档
```

需要项目根目录 `.env` 里的 ESPN league id / cookies（见 `.env.example`）和 `managers.json`（经理真名，不入库）。

## 文件

| 文件 | 作用 |
|---|---|
| `league.py` | ESPN 数据：积分、每日阵容、赛程日期，已结算的日子缓存在 `out/cache/` |
| `analysis.py` | 积分历史、球员价值（赛季 + 近 15 场各半，z 值加权）、对阵强弱、排位 |
| `build.py` | 生成 `dashboard.json`：总览、积分榜、分项、场均排行榜、赛前阵容、赛后复盘等 |
| `docs.py` | 把数据集和页面写成 Claude Artifact（Data 类型）的存储文档 |
| `page/index.html` | 当前线上页面（视觉分析版，单页滚动） |
| `page/index.tabs.html` | 旧的标签页版 |
| `page/index.draft.html` / `index.story.html` / `index.analysis.html` | 其他设计稿 |

## 不在仓库里的东西

- `dashboard/out/`：生成的数据（含其他经理真名），只在本地。
- 每晚 22:15 PT 的自动更新是 Claude 桌面端的本地定时任务（build → 写点评 → 上传 → 更新数据集），离开 Claude Code 后不会运行。
