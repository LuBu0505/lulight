---
name: music-download
version: 1.0.0
description: 音乐下载与曲库构建统一技能包（通道决策 + 4 种工作流 + 可运行脚本）。当用户要下载歌曲/背景音乐/纯音乐/OST/歌单、批量建曲库、从 B 站分 P 合集或整段合辑取单曲、做直播/晨读/活动背景音乐库时使用。内含网易云 / B 站 / QQ 音乐通道实测结论、412 与 403 绕过、试听片段识别、断点续跑、ffmpeg 切分 / 淡入淡出 / 响度归一化、歌单文档模板。
author: LuBu0505
tags: [music, download, yt-dlp, bilibili, netease, ffmpeg, playlist, batch]
---

# 音乐下载与曲库构建（music-download）

把「找歌 → 探测通道 → 批量下载 → 质检 → 切分/统一响度 → 输出歌单文档」的实战方法沉淀为一个自包含 skill。
核心事实：**本类任务 90% 的失败来自「没探测就直接全量跑」**——先小样本探针，再决定通道，再全量。

## 一、触发语义

| 用户说 | 进入哪条工作流 |
|---|---|
| "下载这几首歌 / 这批歌单 / 某个歌手的 N 首" | **A. 单曲清单 → 多通道下载器** |
| "这个 B 站合集 / 分 P 视频 / OST 合集全下下来" | **B. B 站分 P 合集** |
| "整段合辑 / 一小时纯音乐里切出单曲" | **C. 合辑切分** |
| "做个晨读/直播/活动背景音乐库、出歌单文档" | **D. 曲库编排 + 歌单文档** |
| "只要一首歌 / 单曲" | A 的 `--list` 单项，或 `bili_playlist.py --bvids <BV>` |

## 二、第一原则（不可跳过）

| # | 原则 |
|---|---|
| 1 | **先探测，后全量**：任何批量任务，先只下 1–3 首跑通全链路，确认文件大小/时长/码率正常，再放开跑 |
| 2 | **通道有顺序**：单曲按 `网易云 song → QQ 音乐 → B 站 → 网易云 MV` 依次尝试，任一成功即停 |
| 3 | **试听片段一律判失败**：`< 1.0~1.5 MB` 或时长 `< 100 s` 的产物直接判失败，移入 `_trash`，换下一通道 |
| 4 | **断点续跑是默认值**：目标文件已存在且达标就 SKIP；脚本可反复执行，不重复下载 |
| 5 | **B 站搜索 412 必须停**：一次 412 就指数退避（180s → 360s → 720s → 1440s）或切指直链（BV 号），不要连打 |
| 6 | **清理只用 rename**：沙箱对批处理里的 `os.remove` 会触发 safe-delete 保护直接中断进程 → 统一 `os.rename` 进 `_trash/` |
| 7 | **不硬编码曲名清单到脚本**：曲目清单外置 JSON/TSV，脚本只管流程 |
| 8 | **产出必带证据**：log + `*_result.json`（文件名/大小/时长/码率/来源）+ 歌单 md |

## 三、环境准备

### 3.1 工具链

| 工具 | 作用 | 检查方式 |
|---|---|---|
| Python 3.10+ | 跑脚本 | `python --version` |
| yt-dlp | 真实提取音频流 | `python -m yt_dlp --version` |
| ffmpeg / ffprobe 6+ | 转码、切分、淡入淡出、响度、探测 | `ffmpeg -version` |

安装：`python -m pip install -U yt-dlp`，ffmpeg 放 PATH 或通过 `--ffmpeg-dir <bin目录>` 指定。
脚本默认用 `sys.executable -m yt_dlp` 调 yt-dlp，可用 `--python <解释器>` 改为带 yt-dlp 的解释器。

### 3.2 通道现状（实测，随网络/时间会变，**每次开工先复测**）

| 通道 | 入口 | 状态 | 备注 |
|---|---|---|---|
| 网易云 song | `music.163.com/song?id=<id>` | ⚠️ 受限 | 搜索 API 可用；VIP 歌只返回 ~0.5MB/60s 试听；免费歌常见地域 403 → **必须大小+时长双校验** |
| 网易云 MV | `music.163.com/mv?id=<id>` | ⚠️ 部分可用 | 同受地域限制 |
| B 站（指定 BV） | `bilibili.com/video/<BV>/?p=<N>` | ✅ 最稳 | 直链稳定，分 P 逐首；**首选兜底与合集源** |
| B 站（搜索） | `yt-dlp "bilisearch1:<q>"` | ⚠️ 常 412 | 设备 `android/iphone/tv` 都试；412 就冷却；**别批量依赖它** |
| QQ 音乐 | `y.qq.com/n/ryqq/songDetail/<mid>` | ⚠️ 需登录 | 需 `--cookies` 或 `--cookies-from-browser`；smartbox 搜 mid 免登 |
| 酷我 | yt-dlp `kuwo` | ❌ BROKEN | 跳过 |
| YouTube | yt-dlp | ❌ 常不可达（无代理） | 有代理可用 |
| 抖音 / 喜马拉雅 | yt-dlp | ⚠️ 只认具体 URL | 不支持关键词搜索，需用户给分享链接 |
| 咪咕/酷狗/5sing | — | ❌ 无 extractor | 不下；改找同曲的 B 站/网易云源 |

> 设了 `HTTP_PROXY` / `HTTPS_PROXY` 时 yt-dlp 会自动走代理，以上限制大多解锁。没代理就按上表绕。
> 详细探测记录、请求细节见 `references/channels.md`。

### 3.3 通道决策树

```
要下载的目标是——
├─ 有明确歌名列表（n 首，可能带网易云 id）
│   └─ 工作流 A：music_download.py（网易云 song → QQ → B站搜索 → 网易云 MV）
│        └─ 批量总被 412 卡住？→ 改用已有 BV 合集（工作流 B）或让用户给 BV 号
├─ 一个 B 站视频，里面有 N 个分 P（每 P 一首）
│   └─ 工作流 B：bili_playlist.py --bvid <BV>（先 --probe-only 看清单）
├─ 一个 B 站视频，整段 30~90 分钟，里面串了十几首（简介带时间戳）
│   └─ 工作流 C：comp_split.py（时间戳切 / 静音探测切）
└─ 要从旧曲库挑歌拼新主题歌单
    └─ 工作流 D：复用现有文件 + 编号重命名 + 写歌单 md
```

## 四、脚本命令注册表

先 `cd <repo>/skills/music-download/scripts`，所有脚本也接受绝对路径参数。

| 步骤 | 脚本 | 典型命令 |
|---|---|---|
| A1 探针 | `music_download.py` | `python music_download.py --list songs.json --out ./out --limit 2` |
| A2 全量 | `music_download.py` | `python music_download.py --list songs.json --out ./out --work .` |
| A3 补跑失败 | `music_download.py` | 同上（失败清单 `music_download_failed.json` 自动跳过已达标的，重跑即可；可 `--only-failed`） |
| B1 抓分 P 清单 | `bili_playlist.py` | `python bili_playlist.py --bvid BV1yYXrBxEXF --probe-only` |
| B2 下载分 P 合集 | `bili_playlist.py` | `python bili_playlist.py --bvid BV1yYXrBxEXF --out ./凡人修仙传BGM --prefix FR` |
| B3 下单个/多个 BV 整段 | `bili_playlist.py` | `python bili_playlist.py --bvids BV1xx,BV1yy --out ./out` |
| C1 按时间戳切分 | `comp_split.py` | `python comp_split.py --src full.mp3 --out-dir ./out --marks-file marks.tsv` |
| C2 静音探测切分 | `comp_split.py` | `python comp_split.py --src full.mp3 --out-dir ./out --detect-silence --auto-prefix A` |
| C3 统一响度 | `comp_split.py` | `python comp_split.py --src full.mp3 --out-dir ./out --marks-file marks.tsv --loudnorm -23` |
| 备用：取 QQ 音乐 cookie | `extract_browser_cookies.py` | `python extract_browser_cookies.py --port 9222 --out cookies.txt` |

各脚本 `--help` 有完整参数。以下为关键约定。

### 4.1 `music_download.py` 输入清单 `songs.json`

```json
[
  {"name": "黄昏", "artist": "周传雄", "netease_id": 25638169},
  {"name": "高山流水", "artist": "古筝"},
  {"title": "River Flows in You - Yiruma"}
]
```

- `name`（或 `title`）+ `artist` 必需，`netease_id` 可选（有则跳过搜索直接下）。
- 输出文件名：`<name>-<artist>.mp3`（经 `sanitize_stem` 清洗）。
- `--min-size-mb` 默认 `1.0`，`--min-duration` 默认 `0`（有试听风险时建议设 `100`）。
- 失败原因写入日志；`--only-failed` 只重跑上次 `status=FAIL` 的条目。

### 4.2 `bili_playlist.py` 输出约定

- 分 P 模式输出 `<out>/<prefix><idx:03d>_<曲名>.mp3`，如 `FR001_不凡.mp3`、`GJ001_凤鸣榣山.mp3`。
- `--probe-only` 只抓 `pages[]`（page / part / duration）写入 `<work>/_<bvid>_titles.tsv` 并打印前 20 条。
- `--bvids` 模式：每个 BV 一首整段，输出 `<out>/<BV标题清洗后>.mp3`；标题可取 `api.bilibili.com/x/web-interface/view?bvid=` 的 `data.title`。

### 4.3 `comp_split.py` 切分表 `marks.tsv`

```tsv
0	134	B01_Prelude in C-Bach.mp3
134	380	B02_Arabesque No.1-Debussy.mp3
380	622	B03_Consolation No.3-Liszt.mp3
```

- 每行：`start秒 <TAB> end秒 <TAB> 输出文件名`（`start` 可省末列则自动命名 `{auto_prefix}{i:02d}.mp3`）。
- 不写 marks、用 `--detect-silence` 时：ffmpeg `silencedetect` 找出静音段，把相邻静音之间当一首；
  参数 `--silence-noise -42dB --silence-dur 2`。**切完必须人工听 3 首确认边界**（开头/结尾/长静音间奏会切错）。
- `--fade-in 2 --fade-out 3`：默认开；`--loudnorm -23` 开响度归一化（建议与 `--loudnorm-tp -2`）。
- 幂等：目标已存在且 >0.5MB 跳过；响度阶段完成后写 `_normalized.flag`。

## 五、质量红线（下载后逐项过）

| 检查项 | 标准 | 判定方式 |
|---|---|---|
| 完整版 | 非试听片段：≥1.0MB 且时长 ≥100s（短曲/配乐可放宽到 ≥30s+人工确认） | `ffprobe -show_entries format=duration,bit_rate` |
| 格式 | MP3 192kbps / 44.1kHz / 立体声（B 站源可 `--audio-quality 0` 再转 192k） | ffprobe / 文件名+日志 |
| 响度（同播放列表内） | EBU R128 `-23 LUFS`，TP `-2dB`，LRA `7` | `ffmpeg -i x.mp3 -af loudnorm=print_format=json -f null -` |
| 命名 | `{前缀}{编号:03d}_{曲名}-{演奏者}.mp3`，去非法字符 `\ / : * ? " < > \| ' , . !` | 脚本 `sanitize_stem` |
| 排序 | 编号即播放顺序（A01…/B01…/C01…），整目录拖入播放器按段成组 | 目录列表 |
| 交付物 | 音频 + `*_result.json` + 歌单 md（模板见 `references/workflows.md`） | 人工 |

## 六、坑位速查（最高频的 10 个）

1. **没探针就跑全量** → 白等几十分钟才发现整条通道炸了。先 `--limit 2`。
2. **网易云 VIP 试听片段** 混进曲库 → 用大小 + 时长双阈值拦（`music_download.py` 已内建）。
3. **B 站搜索 412** 后脚本还在连打 → 冷却指数退避；该批直接停、改直链/换时间。
4. **`os.remove` 被 safe-delete 拦截中断** → 循环里只 `os.rename` 到 `_trash/`。
5. **ffmpeg loudnorm 慢**（约 20s/首）→ 30 首 ≈ 10 分钟，Bash 超时风险；分段/后台跑 + flag 断点。
6. **中文路径** ffmpeg 偶发报错 → 先复制到 ASCII 临时路径处理完再改名回中文。
7. **Bash 跨命令不持久**（cwd / 变量 / 临时文件）→ 全部绝对路径，长任务写状态文件。
8. **yt-dlp `--print` 的 TSV** 里 `\t` 落盘成字面两个字符 → 读取时同时按 `\\t` 和真 tab 切。
9. **文件名非法字符** → `: * ? " < > | / \` + 全角符号统一清掉，必要时截断到 40 字。
10. **把 `--audio-quality 0` 当成 192k**：`0` 是最佳 VBR，想统一码率用 `192K` 或后转 `-b:a 192k`。

细节与修复命令见 `references/troubleshooting.md`。

## 七、工作流速查

- **A 单曲多通道**：`references/workflows.md` §1
- **B 分 P 合集**：§2
- **C 合辑切分**：§3
- **D 曲库编排 + 歌单文档**：§4（含歌单 md 模板、编号规范、分类分组）
- **ffmpeg 配方**（切分、淡入淡出、响度、探测、转码）：`references/ffmpeg-cookbook.md`
- **通道细节 / 探测命令**：`references/channels.md`

## 八、交付前自检清单

- [ ] 探测阶段已看过至少 1 首成功样本的大小/时长/码率
- [ ] 全量结果 `SKIP / OK / FAIL(DEFER)` 统计已打印，FAIL 已落盘失败清单
- [ ] 文件数量、总大小、总时长与清单一致（核对 `result.json`）
- [ ] 试听片段（<1MB）数量为 0，`_trash/` 里都是失败产物
- [ ] 需要同播放列表播的，已统一响度（`-23 LUFS`）并抽检 2 首
- [ ] 歌单 md 已生成：概览表 + 分组表（编号/曲目/时长/大小/码率/备注）
- [ ] 剩余缺口（如 412 待补）已明确告知用户并给出补跑命令
