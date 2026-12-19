# 故障排查（troubleshooting.md）

按「症状 → 原因 → 处理」组织，全部是实战踩过的坑。

## 1. B 站搜索返回 412 Precondition Failed

- **症状**：`bilisearch1:<q>` 报 `HTTP Error 412: Precondition Failed` 或 `Unable to extract`；换 device 无效。
- **原因**：本机 IP 被 B 站搜索接口风控（时段性）。
- **处理**：
  1. 命中一次立即停，指数退避 180s → 360s → 720s → 1440s；
  2. 改用**指定 BV 直链**（`bilibili.com/video/<BV>/?p=N`）——同一时段仍然可用；
  3. 用 WebSearch 找「带曲目时间戳的 BV 合集」，整段下后走工作流 C 切分；
  4. 换网络 / 挂代理 / 次日再试搜索。

## 2. 下载下来只有 0.5MB、时长 60 秒左右

- **原因**：网易云 VIP 歌的试听片段。
- **处理**：大小（≥1.0~1.5MB）与时长（≥100s）**双阈值**判失败；删掉（rename 到 `_trash/`）换下一通道。

## 3. 网易云报 `available in China` / `GeoRestricted` / `403 Forbidden`

- **原因**：出口 IP 被网易云地域限制（拿流后 CDN 403）。
- **处理**：网易云降级为「搜索找 id 用」，下载走 B 站/QQ；有代理就设 `HTTP_PROXY/HTTPS_PROXY`。

## 4. QQ 音乐提示 `login required` / `cookies` / 403

- **原因**：`qqmusic` extractor 需要登录 cookie。
- **处理**：`--cookies cookies.txt` 或 `--cookies-from-browser chrome`；
  若 Chrome 新版 App-Bound Encryption 导致解密失败 → 用 `scripts/extract_browser_cookies.py`
  从已登录的 Chrome（`--remote-debugging-port=9222`）导出 Netscape cookie 文件。
  Cookie 等同凭据，不入库不分享。

## 5. `os.remove` 让整个批量脚本被中断

- **症状**：循环删临时文件到一定数量后，进程突然终止（safe-delete 批量删除保护）。
- **处理**：**不删**，`os.rename` 移入 `_trash/`（脚本已内置 `safe_move`/`safe_delete`）。

## 6. ffmpeg 处理中文路径报错 / 乱码

- **症状**：`No such file or directory` 或输出报错，路径含中文。
- **处理**：先把输入复制到 ASCII 临时路径（如 `_work/tmp_in.mp3`）处理完再 rename 回中文名；
  Python 侧统一 `open(..., encoding='utf-8')` + `subprocess(..., encoding='utf-8', errors='replace')`。

## 7. loudnorm 跑太慢 / Bash 超时

- **原因**：单遍 loudnorm 约 20s/首，30 首 ≈ 10 分钟。
- **处理**：后台跑；脚本按 `_normalized.flag` 断点续跑；或拆成 10 首一批。
  临时文件命名 `_norm_*.mp3`，成功后 `os.replace` 覆盖原文件（原版先 rename 进 `_trash/` 备份）。

## 8. 切分出来的单曲头尾被截断 / 开头有爆音

- **原因**：时间戳取自简介有 ±1s 误差；直接硬切有咔哒声。
- **处理**：`--fade-in 2 --fade-out 3`；时间戳边界向内收 0.3~0.5s；切完人工听首/中/尾三首。

## 9. `--detect-silence` 切出来的段数不对

- **原因**：连续混音没有静音间隔；或片头片尾空白、大段间奏静音被当成边界。
- **处理**：
  - 调阈值：`--silence-noise -36dB`（噪声大）~ `-45dB`（安静）；
  - `--silence-dur 2~3`；
  - 加 `--min-track-sec 20` 过滤碎片；
  - 仍不行 → 改用简介时间戳手工写 `marks.tsv`。

## 10. 分 P 合集的曲名文件不可读（带大段描述 / 非法字符）

- **原因**：`part` 字段有时是 `「凡人修仙传」不凡 - 王铮亮 ...（超长简介）` 或 `合集 p01 卷壹01 凤鸣榣山`。
- **处理**：`bili_playlist.py --clean-mode`（默认 auto）清洗：去掉 `pNN` 前缀前的合集名、去编号前缀、去 ` - 歌手` 后缀、超长取最后一个 `《》` 或截 40 字、清非法字符 `\ / : * ? " < > |`。

## 11. yt-dlp `--print` 输出 TSV 解析失败

- **原因**：Windows 下 yt-dlp 的 `\t` 可能以字面 `\t` 两字符落盘，而不是真制表符。
- **处理**：读取时两种都兼容：`text.split('\\t') if '\\t' in text else text.split('\t')`。

## 12. Bash 工具里跑长任务状态丢失

- **现象**：跨命令 cwd、变量、临时文件不保证保留；工作区外写入被沙箱拦。
- **处理**：全部用**绝对路径**；长任务用 `run_in_background` + 日志文件 + 结果 JSON；需要写工作区外时显式放开沙箱（`dangerouslyDisableSandbox`）。

## 13. 文件名带 `&`、`'` 等导致后续命令失败

- **处理**：`sanitize_stem` 统一清洗：`&`→`and`，删除 `: * ? " < > | ' , . !` 与 `\ /`；压缩连续空格。

## 14. 下载很快但文件只有几 KB / 0 字节

- **原因**：请求被风控返回空页面；或 yt-dlp 只拿到 header。
- **处理**：`file_ok` 大小校验会判失败并 rename 到 `_trash/`；检查日志尾部 yt-dlp 报错；命中 412 按第 1 条处理。

## 15. 想要统一码率却用了 `--audio-quality 0`

- **说明**：`0` = VBR 最佳（V0，约 245kbps 浮动）；要统一 192k 用 `--audio-quality 192K`，
  或后置转码 `-c:a libmp3lame -b:a 192k -ar 44100 -ac 2`。
