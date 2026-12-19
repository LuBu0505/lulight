# music-download skill

音乐下载与曲库构建的**单一技能包**：把「找歌 → 探测通道 → 批量下载 → 质检 → 切分/统一响度 → 歌单文档」
的实战步骤与踩坑结论整理成一条可复用流水线。
适用于 WorkBuddy / 任何读取 `SKILL.md` 的 Agent Harness。

- 入口：[`SKILL.md`](SKILL.md)（触发语义、第一原则、通道决策树、命令表、质量红线、坑位）
- 通道实测矩阵：[`references/channels.md`](references/channels.md)
- 4 种工作流 + 歌单模板：[`references/workflows.md`](references/workflows.md)
- ffmpeg 配方：[`references/ffmpeg-cookbook.md`](references/ffmpeg-cookbook.md)
- 故障排查：[`references/troubleshooting.md`](references/troubleshooting.md)
- 可运行脚本：[`scripts/`](scripts/)

## 目录

```
skills/music-download/
├── SKILL.md
├── README.md
├── references/
│   ├── channels.md            网易云 / B站 / QQ / 酷我 / YouTube 等通道探测结论与命令
│   ├── workflows.md           A 单曲多通道 / B 分P合集 / C 合辑切分 / D 曲库编排
│   ├── ffmpeg-cookbook.md     切分、淡入淡出、loudnorm、silencedetect、ffprobe
│   └── troubleshooting.md     412 / 403 / 试听片段 / 中文路径 / safe-delete / 超时
└── scripts/
    ├── music_download.py           A: 单曲清单多通道下载器（断点续跑 + 412 冷却 + 试听拦截）
    ├── bili_playlist.py            B: B站分P合集 / 多 BV 整段下载器（先抓 pages 清单）
    ├── comp_split.py               C: 整段合辑按时间戳或静音切分 + 淡入淡出 + 响度归一化
    └── extract_browser_cookies.py  从 Chrome CDP 导出 Netscape cookies（QQ音乐登录用）
```

## 快速开始

依赖：Python 3.10+、`yt-dlp`、`ffmpeg/ffprobe`（含在 PATH 或 `--ffmpeg-dir` 指定）。

```bash
python -m pip install -U yt-dlp
cd skills/music-download/scripts

# A. 单曲清单：先探针 2 首，再全量
python music_download.py --list songs.json --out ./out --limit 2
python music_download.py --list songs.json --out ./out

# B. B 站分 P 合集：先看清单再下
python bili_playlist.py --bvid BV1yYXrBxEXF --probe-only
python bili_playlist.py --bvid BV1yYXrBxEXF --out ./凡人修仙传BGM --prefix FR

# C. 合辑切单曲（时间戳表或静音自动探测）
python comp_split.py --src classics.mp3 --out-dir ./out --marks-file marks.tsv --loudnorm -23
python comp_split.py --src wuna.mp3 --out-dir ./out --detect-silence --auto-prefix A
```

`songs.json` 格式：

```json
[
  {"name": "黄昏", "artist": "周传雄", "netease_id": 25638169},
  {"name": "高山流水", "artist": "古筝"}
]
```

## 设计要点

- **先探测再全量**：每条通道 1–3 首验证通过后才放开批量；失败原因落日志与失败清单。
- **通道有优先级**：网易云 song → QQ 音乐 → B 站搜索 → 网易云 MV，任一成功即停。
- **试听片段零容忍**：`< min-size-mb` 或时长不达标的产物判失败移入 `_trash/`，不混进曲库。
- **断点续跑**：产物已达标即 SKIP；全流程可重跑，不重复下载。
- **B 站 412 冷却**：命中 412 指数退避（180s→360s→720s→1440s）；更稳的办法是改用指定 BV 直链。
- **清理用 rename**：`os.remove` 在批量循环中会触发 safe-delete 保护中断进程，统一 rename 到 `_trash/`。
- **同列表响度统一**：需要连播/直播切歌的，统一 `EBU R128 −23 LUFS / TP −2dB`，避免切歌跳音量。

详见 `references/workflows.md` 与 `references/troubleshooting.md`。

## 已验证的来源（样例）

| 源 | BV 号 | 形态 |
|---|---|---|
| 凡人修仙传动画 BGM 合集（144 首） | `BV1yYXrBxEXF` | 144 个分 P，每 P 一曲 |
| 古剑奇谭一 原声全集（101 首） | `BV1eSidYCEAC` | 分 P |
| 仙剑奇侠传三 原声带（25 首） | `BV1rT421C7zA` | 分 P |
| 仙剑奇侠传四 原声 CD 全集（73 首） | `BV1zs4y1s7kR` | 分 P |
| 古风仙侠影视歌曲 100 首 | `BV19z421y7sj` | 分 P |
| 巫娜《空山寂寂》古琴箫合辑 | `BV1HM4y147Vs` | 整段合辑（静音切分） |
| One Hour Classics · 伴读古典音乐 I | `BV1UVmwBMEYd` | 整段合辑（简介时间戳切分） |

> BV 号与可用性会随时间变化，用前先 `--probe-only` 或试下 1 首确认。

## 来源与演进

方法沉淀自 `AI_for_music` 项目实战（2026-05 → 2026-12）：
逐首多通道下载（周传雄 100 首 / 春节 32 首 / 朗读轻音乐 50 首）→
B 站分 P 合集（凡人修仙传 144 首 / 修仙仙侠 311 首）→
合辑切单曲 + 响度统一（晨读背景音乐 30 首）。
