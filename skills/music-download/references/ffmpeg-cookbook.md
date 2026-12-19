# ffmpeg 配方手册（ffmpeg-cookbook.md）

全部为实测跑通的命令。Windows 下路径含空格要加引号；中文路径不稳时先复制到 ASCII 临时路径。

约定：`FF=<ffmpeg可执行文件>`、`FP=<ffprobe可执行文件>`。

## 1. 探测（ffprobe）

```bash
# 时长 + 码率（JSON）
"$FP" -v error -show_entries format=duration,bit_rate -of json input.mp3

# 一行式：时长(秒) 码率(kbps)
"$FP" -v error -show_entries format=duration,bit_rate -of default=noprint_wrappers=1:nokey=1 input.mp3
```

体积门槛（脚本内用）：完整单曲 ≥ 1.0 MB 且 ≥ 100 s；试听片段特征 ≈ 0.5 MB / 60 s。

## 2. 转码为统一 192kbps MP3

```bash
"$FF" -hide_banner -loglevel error -i input.m4a \
  -c:a libmp3lame -b:a 192k -ar 44100 -ac 2 -vn -y output.mp3
```

- `-vn` 丢弃封面/视频流；`-ar 44100 -ac 2` 统一采样率与声道。
- 源是 webm/opus 时同理。

## 3. 按时间戳切分 + 淡入淡出

```bash
# 切 [start, start+dur] 秒：2s 淡入，结束前 3s 淡出，重编码 192k
"$FF" -hide_banner -loglevel error \
  -ss 380.0 -i full.mp3 -t 242.0 \
  -af "afade=t=in:st=0:d=2,afade=t=out:st=239.00:d=3" \
  -c:a libmp3lame -b:a 192k -ar 44100 -ac 2 -y "B03_Consolation No.3-Liszt.mp3"
```

- `-ss` 放 `-i` 前（快速 seek，配合重编码精度足够）；`-t` 是**时长**不是结束点。
- 淡出起点 `st = dur - fade_out`，保证 `st >= 0`。
- 用 `-c copy` 不能加滤镜，切片必须重编码。

## 4. 响度归一化（EBU R128）

```bash
# 单遍（够用，实测 30 首一致）
"$FF" -hide_banner -loglevel error -i in.mp3 \
  -af "loudnorm=I=-23:TP=-2:LRA=7" \
  -c:a libmp3lame -b:a 192k -ar 44100 -ac 2 -y out.mp3
```

- 直播/朗读垫音推荐 `I=-23`（比常规音乐 `-16` 小，不压人声）；音乐曲库常用 `-16`。
- 单遍 20s 左右/首；**30 首 ≈ 10 分钟**，批量时放后台并断点（先写 `_norm_*.mp3` 临时名，成功再替换原文件，原版移入 `_trash/` 备份）。
- 测量当前响度（只读）：

```bash
"$FF" -hide_banner -i in.mp3 -af loudnorm=I=-23:TP=-2:LRA=7:print_format=json -f null - 2>&1 | tail -20
```

## 5. 静音探测（找曲间边界）

```bash
"$FF" -hide_banner -i full.mp3 -af silencedetect=noise=-42dB:d=2 -f null - 2>&1 | grep silence_
```

输出形如：

```
[silencedetect @ ...] silence_start: 315.378
[silencedetect @ ...] silence_end: 318.793 | silence_duration: 3.415
```

切分规则（`comp_split.py --detect-silence` 实现）：

1. 解析所有 `(silence_start, silence_end)`；
2. 第 i 首 = `[上一静音 end（首首为 0）, 本静音 start]`；
3. 丢弃落在一头一尾的静音（片头/片尾空白）；
4. 过滤时长 < `--min-track-sec`（默认 20 s）的疑似切片。

```bash
python comp_split.py --src full.mp3 --out-dir ./out --detect-silence --silence-noise -42dB --silence-dur 2 --dry-run
```

## 6. 拼接（很少用）

```bash
printf "file 'a.mp3'\nfile 'b.mp3'\n" > list.txt
"$FF" -f concat -safe 0 -i list.txt -c copy merged.mp3
```

要求所有片段同编码/同采样率；否则去掉 `-c copy` 走重编码。

## 7. yt-dlp 提取音频的关键参数

```bash
python -m yt_dlp \
  --extract-audio --audio-format mp3 --audio-quality 192K \
  --ffmpeg-location "<ffmpeg bin 目录>" \
  --no-playlist --no-update --socket-timeout 30 \
  --extractor-args "bilibili:device=android" \
  -o "<输出模板>.%(ext)s" "<URL>"
```

| 参数 | 说明 |
|---|---|
| `--audio-quality 192K` | 目标 MP3 码率；`0` 是 VBR 最佳（体积/码率不固定） |
| `--ffmpeg-location` | 指向含 `ffmpeg.exe/ffprobe.exe` 的目录 |
| `--extractor-args bilibili:device=android|iphone|tv` | B 站设备伪装，逐个试 |
| `--playlist-items N` | 分 P 只下第 N P（配合 `?p=N`） |
| `--no-playlist` | 阻止误把整个合集当播放列表展开 |
| `--cookies` / `--cookies-from-browser` | QQ 音乐等需登录源 |
| `--proxy http://...` | 或环境变量 `HTTP_PROXY/HTTPS_PROXY` |
| `--simulate` / `--get-duration` | 只探测不下载 |
