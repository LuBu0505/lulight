# 四种工作流（workflows.md）

按目标形态选一条走。所有脚本在 `skills/music-download/scripts/` 下，参数见 `--help`。

---

## 1. 工作流 A：单曲清单 → 多通道下载器

**适用**：用户给出一批歌名（歌手+曲名，可带网易云 id），如"周传雄 100 首""春节聚会 32 首""朗读轻音乐 50 首"。

### 步骤

1. **落清单** `songs.json`（曲名/歌手必填，`netease_id` 可选）：

```json
[
  {"name": "黄昏", "artist": "周传雄", "netease_id": 25638169},
  {"name": "朋友", "artist": "周华健"},
  {"name": "高山流水", "artist": "古筝"}
]
```

2. **探针 2–3 首**，验证全链路（通道、ffmpeg、文件名、大小）：

```bash
python music_download.py --list songs.json --out ./春节聚会脐橙 --limit 3 --work .
```

3. 看探针日志：`OK | netease song <id>`、`OK | bilibili`、`OK | qqmusic` 或 `FAIL/DEFER`。
   - 若 3 首里 2 首以上 `DEFER | bilibili 412` 且网易云也都失败 → **停，换工作流 B（找 BV 合集）**；
   - 若 `OK` 且文件 ≥1MB、时长合理 → 进入全量。

4. **全量跑**（建议后台，日志落 `music_download.log`）：

```bash
python music_download.py --list songs.json --out ./春节聚会脐橙 --work . --min-duration 100
```

5. **补跑失败**：`music_download_failed.json` 记录了失败项。等冷却（或换时段）后：

```bash
python music_download.py --list songs.json --out ./春节聚会脐橙 --work . --only-failed
```

6. **验收**：`OK / SKIP / FAIL(DEFER)` 汇总；目录 `*.mp3` 数量与大小；`_trash/` 里是被否决的试听片段/半截文件。

### 文件名约定

`<曲名>-<歌手>.mp3`，例：`黄昏-周传雄.mp3`、`故乡的原风景-宗次郎.mp3`。
清洗规则见 `scripts/music_download.py::sanitize_stem`（去 `\ / : * ? " < > | ' , . !`，`&`→`and`）。

### 实测注意

- 网易云 VIP 歌会产出**约 60 秒 / 0.5MB 的试听片段**：`--min-duration 100` + `--min-size-mb 1.0` 双阈值直接拦住；
- 酷我不可用、YouTube 不可达（无代理）——不要浪费时间在它们上面；
- 失败项多为该曲在网易云被 VIP 锁、B 站搜索恰好 412 冷却中，换个时段重跑往往能补上。

---

## 2. 工作流 B：B 站分 P 合集 → 逐首下载

**适用**：一个 BV 号下有 N 个分 P，每 P 就是一首完整曲子（游戏 OST/动画原声/影视合集最常见）。

### 步骤

1. **抓清单**（只读 API，不下载）：

```bash
python bili_playlist.py --bvid BV1yYXrBxEXF --probe-only --work .
# 产出 _BV1yYXrBxEXF_titles.tsv:  idx <TAB> part <TAB> duration_s
```

检查：首 P 是主题曲还是合集总览？中间有多少"超短片花"（<30s 可跳过）？标题是否带大段描述（需清洗）？

2. **试 1–2 P**：

```bash
python bili_playlist.py --bvid BV1yYXrBxEXF --out ./凡人修仙传BGM --prefix FR --work . --only 1,2
```

3. **全量下载**（断点续跑，目标已存在 ≥0.5MB 跳过）：

```bash
python bili_playlist.py --bvid BV1yYXrBxEXF --out ./凡人修仙传BGM --prefix FR --work .
```

4. **产生 result.json**（供歌单文档用）：脚本落 `<work>/<bvid>_result.json`，每首：`idx/tag/name/file/status/duration_sec/kbps/size_mb`。

5. **写歌单 md**（见 §4 模板），按前缀 `FR001…` 编号即播放顺序。

### 命名与清洗

- 输出 `FR001_不凡.mp3`、`GJ001_凤鸣榣山.mp3`；
- 分 P 标题常见两类脏数据：
  - `合集名 p01 卷壹01 凤鸣榣山` → 取 `pNN` 后面的部分再去编号前缀；
  - `「凡人修仙传」不凡 - 王铮亮 ... 大段简介` → 取最后一个书名号内容或截断到 40 字，去 ` - 歌手` 后缀。
- 多个合集用不同前缀区分（GJ=古剑 / X3=仙剑三 / X4=仙剑四 / FR=凡人 / GF=古风影视）。

### 多 BV 整段（非分 P）

一个 BV 就是一首歌（MV/现场/纯音乐视频）：

```bash
python bili_playlist.py --bvids BV1xxxx,BV1yyyy --out ./补充单曲 --work .
```

标题来自 `view` API 的 `data.title`，清洗后作文件名。

### 实测注意

- 分 P 合集是**绕开搜索 412 的最优解**：直链稳定、一次抓完；
- 每个分 P 下载独立重试 3 次（超时/偶发失败），失败不中断整批；
- 144 首约 430MB / 324 分钟，全程 ~15 分钟；别用 `--audio-quality 0`（VBR）要固定码率用 `192K`。

---

## 3. 工作流 C：整段合辑 → 切分成单曲

**适用**：一个 30–90 分钟的长视频（纯音乐合辑、古典合集、电台），里面串了十几首。
B 站源常见两种定位方式：**简介自带时间戳** 或 **曲间有静音**。

### 步骤

1. **整段下载到源目录**（不切）：

```bash
python bili_playlist.py --bvids BV1UVmwBMEYd --out ./_source_audio --work .
```

2. **拿时间轴**：

- 方式一（推荐）：打开视频简介，抄时间戳 → 写成 `marks.tsv`：

```tsv
0	134	B01_Prelude in C-Bach.mp3
134	380	B02_Arabesque No.1-Debussy.mp3
380	622	B03_Consolation No.3-Liszt.mp3
```

- 方式二（无时间戳）：先探测静音边界再自动切：

```bash
python comp_split.py --src _source_audio/wuna.mp3 --out-dir ./晨读背景音乐 --detect-silence --auto-prefix A --dry-run
# 输出静音段 (start,end) 与建议的曲边界；确认后去掉 --dry-run 真切
```

3. **切分 + 淡入淡出**（2s 淡入 / 3s 淡出，防直播切歌爆音）：

```bash
python comp_split.py --src wuna.mp3 --out-dir ./晨读背景音乐 --marks-file wuna_marks.tsv --fade-in 2 --fade-out 3
```

4. **统一响度到 −23 LUFS**（同一播放列表内电平一致，切歌不跳音量；源素材电平差可达 ~19dB）：

```bash
python comp_split.py --src wuna.mp3 --out-dir ./晨读背景音乐 --marks-file wuna_marks.tsv --loudnorm -23 --loudnorm-tp -2
```

> 响度阶段很慢（约 20s/首）；脚本按 `_normalized.flag` 断点，可重跑。原版备份进 `_trash/`。

5. **人耳抽检 3 首**（第一首/中间一首/末尾一首）：边界有没有截掉头尾？淡入淡出是否自然？响度是否一致？

### 静音探测切分的陷阱

- 曲间有 >2s 静音才能切开；连续无缝混音（DJ/串烧）切不了，改用时间戳；
- 长静音（如 10s 空白）会被当成分界；开头/结尾的静音要丢掉；
- 琥珀色：`--silence-noise -42dB --silence-dur 2` 是实测可用默认；噪声大的源调到 `-36dB`。

---

## 4. 工作流 D：曲库编排 + 歌单文档

**适用**：从已有多个曲库挑歌拼新主题（晨读、直播、活动、电台），复用已下好的单曲、只补缺口。

### 步骤

1. **盘点现有曲库**：列目录 → 读各自 result.json → 选出满足主题的（如"纯器乐、无人声、慢速、不抢读"）。
2. **编号规划**：整目录按编号排序即播放顺序，例如：
   - `A01–A15` 古文晨读（古琴/古筝/箫）
   - `B01–B13` 英文晨读（西方轻柔古典）
   - `C01–C02` 开场/收尾
3. **缺口用工作流 B/C 补**；复用文件直接 copy 并改名为目标编号（`A11_高山流水-古筝.mp3`）。
4. **统一质量**：对所有文件过 `--loudnorm -23`（`comp_split.py --loudnorm-only --out-dir <dir>` 可只做归一化）。
5. **生成 result.json**（`file/size_mb/duration/duration_sec/kbps`）→ 写歌单 md。

### 歌单 md 模板

```markdown
# <主题>歌单（例如：每日晨读直播背景音乐歌单）
### <一句话说明：时长分配 / 风格>

> 生成时间：YYYY-MM-DD
> 交付：**N 首真实音频**，共 XX MB / 约 X 小时 XX 分，目录 `<目录>/`
> 格式：MP3 192kbps 全统一；2 秒淡入 + 3 秒淡出 + EBU R128 −23 LUFS 响度归一化，可直接拖入 OBS 播放列表循环
> 选曲原则：纯器乐、无人声、无强节拍、动态平缓、无戏剧性高潮

---

## 一、交付概览

| 段落 | 用途 | 首数 | 时长合计 | 曲风 |
|---|---|---:|---|---|
| **A 段** | 古文晨读（10 min） | 15 | 约 80 min | 古琴 / 箫 / 古筝 |
| **B 段** | 英文晨读（10 min） | 13 | 约 63 min | 古典 / 浪漫 / 印象派钢琴 |
| 合计 | — | **N** | **约 XXX min** | — |

---

## 二、A 段 · <用途>（N 首）

来源说明：A01–A10 来自 <BV 号 + 合辑名>（切分自 <原曲>），A11–A15 复用工作区已有单曲。

| 编号 | 曲目 / 演奏者 | 时长 | 大小 | 码率 | 场景备注 |
|---|---|---|---:|---:|---|
| A01 | 空山寂寂 — 巫娜 | 5:15 | 7.22 MB | 192k | 空山无人，开场定气 |
```

其它常用段落（来自实战歌单）：

- **曲库总览表**（凡人修仙传/修仙仙侠）：`| 分类 | 首数 | 说明 |`，再逐组列明细表；
- **使用建议**：轮换表 / 每段配曲数 / 时间安排（如晨读 20 分钟 = 古文 10min 2–3 首 + 英文 10min 2 首）；
- **来源与版权**：标注源 BV 号与抓取日期；提取版配乐注明"从正片提取、可能不完整"。

### 编号前缀约定（实战）

| 前缀 | 含义 |
|---|---|
| `A01…` / `B01…` / `C01…` | 播放段落顺序 |
| `GJ` / `X3` / `X4` / `FR` / `GF` | 古剑 / 仙剑三 / 仙剑四 / 凡人 / 古风影视 |
| `FR001…` | 分 P 序号即原合集顺序 |
