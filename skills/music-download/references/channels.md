# 通道与平台探测参考（channels.md）

> 所有结论来自 2026-10 ~ 2026-11 实测（中国大陆家宽出口 IP）。
> 平台限流/地域策略随时间与出口 IP 变化，**每次批量前先用 1 首歌复测当前通道**。

## 0. 开工先跑的三条探测命令

```bash
# 1) 通道是否活着：B站指定 BV 直链
python -m yt_dlp -f bestaudio/best --get-duration "https://www.bilibili.com/video/BV1HM4y147Vs"

# 2) B站搜索是否被 412（若报 HTTP Error 412 就是被限，立即停手）
python -m yt_dlp --simulate "bilisearch1:高山流水 古筝"

# 3) 网易云搜索 API 是否可用（返回 songs 数组即正常）
curl -s -X POST "https://music.163.com/api/search/get" \
  -H "User-Agent: Mozilla/5.0" -H "Referer: https://music.163.com" \
  -d "s=黄昏 周传雄&type=1&limit=3&offset=0" | head -c 400
```

判定口诀：**B 站直链通 → 全流程可做；搜索 412 → 走直链/合集，不逐首搜；网易云返回试听 → 记为次选。**

---

## 1. 网易云音乐（music.163.com）

### 1.1 搜索（免登录）

```http
POST https://music.163.com/api/search/get
Content-Type: application/x-www-form-urlencoded
User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) ...
Referer: https://music.163.com

s=<关键词>&type=1&limit=3&offset=0
```

- `type=1` → 歌曲，响应 `result.songs[]`，取 `id`；
- `type=100` → MV，响应 `result.mvs[]`，取 `id`；
- 实测本机 IP 下此接口**一直可用**（未被地域封）。

多查询变体提高命中率：`"{artist} {name}"`、`"{name} {artist}"`、`"{name}"`、`"{name} 现场"`、`"{name} 演唱会"`、`"{name} MV"`。

### 1.2 下载

URL：`https://music.163.com/song?id=<songId>`（MV：`https://music.163.com/mv?id=<mvId>`），
交由 `yt-dlp --extract-audio --audio-format mp3`。

实测行为（本机 IP）：

| 情形 | yt-dlp 结果 | 识别特征 |
|---|---|---|
| VIP 歌 | 产出 ~0.5MB、约 60s 的试听片段 | 文件 < 1.5MB 或时长 < 100s → **判失败** |
| 免费歌 | 拿到 exhigh 流后下载 `HTTP 403 Forbidden` | `available in China` / `GeoRestricted` / `403` |
| 网易云 MV | 部分能下，部分地域限制 | 同 403/geo 特征 |

**结论**：网易云做「搜索找个 id」很好，做「下载」只能当次选，必须大小+时长双校验拦试听片段。

---

## 2. B 站（bilibili.com）—— 最稳的通道

### 2.1 三种用法

| 形态 | 命令/URL | 适用 |
|---|---|---|
| 指定 BV 整段视频 | `https://www.bilibili.com/video/<BV>/` | 单曲、MV、整段合辑 |
| 指定 BV 的某个分 P | `https://www.bilibili.com/video/<BV>/?p=<N>` | 分 P 合集（每 P 一首，主流 OST 形态） |
| 关键词搜索 | `yt-dlp "bilisearch1:<query>"` | ⚠️ 本机 IP 常 412，仅作兜底 |

### 2.2 抓分 P 清单（免登录、稳定）

```http
GET https://api.bilibili.com/x/web-interface/view?bvid=<BV>
User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36
Referer: https://www.bilibili.com/
```

响应 `data.pages[]` 每项含 `page`（分 P 序号）、`part`（标题）、`duration`（秒）；
`data.title` 为合集标题。`bili_playlist.py --probe-only` 就是调它并落成 `_<bvid>_titles.tsv`。

### 2.3 搜索 412 及其处理

- 症状：`HTTP Error 412: Precondition Failed` / `Unable to extract`；
- 换 `--extractor-args "bilibili:device=android|iphone|tv"` 逐一试，**多数时候无效**（限的是 IP/会话）；
- 正确姿势：**命中一次 412 立刻停**，按指数退避 `180s → 360s → 720s → 1440s` 冷却；
- 长期解法：改用已搜好的 BV 号直链（稳定、~10MB/s），或换网络/挂代理；或第二天再跑搜索。
- 实测：指定 BV 号直链（含 `?p=N`）在搜索 412 的同一时段**仍然可用**。

### 2.4 音频规格

- 未登录最高约 128kbps m4a/opus 流；yt-dlp `--extract-audio --audio-format mp3 --audio-quality 0|192K` 转 192kbps MP3；
- 速度快（整段合集几分钟下完），是构建大曲库（100+ 首）的首选。

---

## 3. QQ 音乐（y.qq.com）

### 3.1 搜索 mid（免登录）

```http
GET https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg?is_xml=0&key=<urlencoded "歌名 歌手">&g_tk=5381&format=json&inCharset=utf-8&outCharset=utf-8&notice=0&platform=yqq&needNewCode=1&uin=0
User-Agent: Mozilla/5.0
Referer: https://y.qq.com/
```

响应 `data.song.itemlist[]`：`{name, mid, singer}`（旧字段 `docid/id` 也可参考）。取匹配项的 `mid`。

### 3.2 下载（需登录 cookie）

URL：`https://y.qq.com/n/ryqq/songDetail/<mid>`，yt-dlp `qqmusic` extractor。

- 方式 A：`--cookies cookies.txt`（Netscape 格式）；
- 方式 B：`--cookies-from-browser chrome`（新 Chrome 的 App-Bound Encryption 可能导致解密失败）；
- 方式 C（A/B 都失败时）：用 Chrome 远程调试导出明文 cookie →
  `scripts/extract_browser_cookies.py`（Chrome 以 `--remote-debugging-port=9222` 启动、
  打开并登录 y.qq.com/music.163.com；脚本走 CDP `Network.getCookies` 导出 Netscape 文件）。
- 登录态 cookie 名参考：QQ 音乐 `qqmusic_key` / `uin` / `wxuin`；网易云 `MUSIC_U` / `MUSIC_A`。

> Cookie 文件等同登录凭据：**不入库、不外发**，用完放本地或删除。本仓库不提交任何 `cookies.txt`。

---

## 4. 其它平台

| 平台 | yt-dlp extractor | 状态 | 说明 |
|---|---|---|---|
| 酷我 kuwo | `kuwo` | ❌ CURRENTLY BROKEN | 跳过 |
| YouTube | 默认 | ❌ 连接超时（无代理） | 有代理时正常 |
| 抖音 douyin | 内建 | ⚠️ 仅具体 URL | 不支持关键词搜索，需用户给分享链接 |
| 喜马拉雅 ximalaya | 内建 | ⚠️ 仅具体 URL | 同上 |
| 咪咕 / 酷狗 / 5sing / 千千 | 无 | ❌ | 不在支持范围，换同曲 B 站/网易云源 |

## 5. 代理

yt-dlp 自动读取环境变量：

```bash
HTTP_PROXY=http://127.0.0.1:7890 HTTPS_PROXY=http://127.0.0.1:7890 \
  python music_download.py --list songs.json --out ./out
```

有可用代理时：网易云/YouTube/QQ 的限制基本解除，可把通道顺序里的网易云提前。

## 6. 通道优先级总表（脚本实现的默认顺序）

单曲（`music_download.py`）：

```
1. 网易云 song（有 netease_id 用 id；否则搜索 API 取名）
2. QQ 音乐（仅当提供 cookie 时启用）
3. B 站搜索 bilisearch1（带 412 冷却，命中即停）
4. 网易云 MV
→ 全失败：status=FAIL 写失败清单，冷却后重跑或换人工 BV
```

合集/已知 BV（`bili_playlist.py`）：直接 B 站直链，**不经过搜索**，最稳。
合辑（`comp_split.py`）：先 `bili_playlist.py --bvids <BV> --out ./_src` 整段下载到源目录，再切。
