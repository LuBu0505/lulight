#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单曲清单多通道下载器（工作流 A）

通道顺序（任一成功即停）：
  1) NetEase song（有 netease_id 用 id；否则走搜索 API 取名）
  2) QQ 音乐（仅当提供 --cookies / --cookies-from-browser 时启用）
  3) B 站搜索 bilisearch1（带 412 指数冷却）
  4) NetEase MV

特性：
  - 断点续跑：目标 mp3 已存在且达标（大小 + 可选时长）即 SKIP
  - 试听片段拦截：< min-size-mb 或 时长 < min-duration 一律判失败并移入 _trash/
  - 失败清单：<work>/music_download_failed.json，可用 --only-failed 重跑
  - 日志：<work>/music_download.log

清单 songs.json：
  [{"name": "黄昏", "artist": "周传雄", "netease_id": 25638169},
   {"name": "高山流水", "artist": "古筝"},
   {"title": "River Flows in You - Yiruma"}]

用法：
  python music_download.py --list songs.json --out ./out --limit 2
  python music_download.py --list songs.json --out ./out --work .
  python music_download.py --list songs.json --out ./out --work . --only-failed
"""
import argparse
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BILI_COOLDOWN_UNTIL = 0.0
BILI_412_COUNT = 0

# 运行期配置（由 main 填充）
CFG = {
    'PYTHON': sys.executable,
    'FFDIR': '',
    'FFMPEG': 'ffmpeg',
    'FFPROBE': 'ffprobe',
    'OUT': '.',
    'WORK': '.',
    'MIN_SIZE_MB': 1.0,
    'MIN_DURATION_S': 0,
    'COOKIE_ARGS': [],
    'MAX_COOLDOWN_S': 300,
    'TIMEOUT_S': 240,
    'LOG': 'music_download.log',
}

INVALID = str.maketrans('', '', '\\/:*?"<>|\r\n\t')


def log(msg):
    line = f'[{time.strftime("%H:%M:%S")}] {msg}'
    try:
        with open(CFG['LOG'], 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        try:
            sys.stdout.buffer.write((line + '\n').encode('utf-8'))
            sys.stdout.buffer.flush()
        except Exception:
            pass


def sanitize_stem(s):
    s = (s or '').strip()
    s = s.replace('&', 'and').replace('/', ' ').replace('\\', ' ')
    for ch in [':', '*', '?', '"', '<', '>', '|', "'", ',', '.', '!']:
        s = s.replace(ch, '')
    while '  ' in s:
        s = s.replace('  ', ' ')
    return s.strip()[:80] or 'track'


def safe_move(path):
    """移入 _trash/（不要用 os.remove：批量循环里会触发 safe-delete 保护中断进程）。"""
    if not path or not os.path.exists(path):
        return
    trash = os.path.join(CFG['OUT'], '_trash')
    try:
        os.makedirs(trash, exist_ok=True)
        dst = os.path.join(trash, f'{int(time.time() * 1000)}_{os.path.basename(path)}')
        os.rename(path, dst)
    except OSError:
        pass


def probe_duration(path):
    try:
        r = subprocess.run(
            [CFG['FFPROBE'], '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', path],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        return float((r.stdout or '0').strip() or 0)
    except Exception:
        return 0.0


def file_ok(stem):
    target = os.path.join(CFG['OUT'], stem + '.mp3')
    if not os.path.exists(target):
        return False
    if os.path.getsize(target) / 1048576 < CFG['MIN_SIZE_MB']:
        return False
    if CFG['MIN_DURATION_S'] > 0:
        dur = probe_duration(target)
        if dur and dur < CFG['MIN_DURATION_S']:
            return False
    return True


def cleanup_stem(stem):
    """清掉该 stem 的失败/半截产物（移入 _trash）。"""
    for ext in ('.mp3', '.m4a', '.mp4', '.webm', '.part', '.ytdl'):
        p = os.path.join(CFG['OUT'], stem + ext)
        if os.path.exists(p):
            safe_move(p)


def finalize(stem):
    """yt-dlp 若产出非 mp3 的音频，用 ffmpeg 转成 192k mp3；成功返回 True。"""
    target = os.path.join(CFG['OUT'], stem + '.mp3')
    if os.path.exists(target):
        return True
    for ext in ('.m4a', '.webm', '.mp4', '.opus', '.aac', '.flac'):
        src = os.path.join(CFG['OUT'], stem + ext)
        if not os.path.exists(src):
            continue
        try:
            subprocess.run(
                [CFG['FFMPEG'], '-hide_banner', '-loglevel', 'error', '-i', src,
                 '-vn', '-c:a', 'libmp3lame', '-b:a', '192k', '-ar', '44100', '-ac', '2',
                 '-y', target],
                capture_output=True, timeout=300)
        except Exception:
            pass
        if os.path.exists(target):
            safe_move(src)
            return True
    return False


def run_yt_dlp(url, stem, device='android'):
    out_stem = os.path.join(CFG['OUT'], stem)
    cmd = [CFG['PYTHON'], '-m', 'yt_dlp',
           '--extract-audio', '--audio-format', 'mp3', '--audio-quality', '0',
           '-o', out_stem + '.%(ext)s', url,
           '--no-playlist', '--no-update', '--socket-timeout', '30',
           '--extractor-args', f'bilibili:device={device}']
    if CFG['FFDIR']:
        cmd += ['--ffmpeg-location', CFG['FFDIR']]
    if CFG['COOKIE_ARGS']:
        cmd += CFG['COOKIE_ARGS']
    try:
        return subprocess.run(cmd, cwd=CFG['OUT'], capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=CFG['TIMEOUT_S'])
    except subprocess.TimeoutExpired as e:
        class _R:
            stdout = (e.stdout or '') if isinstance(e.stdout, str) else ''
            stderr = 'TIMEOUT'
        return _R()


def attempt(stem, url, device='android'):
    """跑一次 yt-dlp + 校验 + 清理失败产物。成功返回 True。"""
    r = run_yt_dlp(url, stem, device)
    time.sleep(0.5)
    finalize(stem)
    if file_ok(stem):
        return True
    cleanup_stem(stem)
    return False


# ---------------------------------------------------------------------------
# 搜索
# ---------------------------------------------------------------------------
def search_netease(query, stype):
    """网易云搜索：stype=1 歌曲，stype=100 MV。返回首个 id 或 None。"""
    try:
        url = 'https://music.163.com/api/search/get'
        data = urllib.parse.urlencode(
            {'s': query, 'type': stype, 'limit': 3, 'offset': 0}).encode()
        req = urllib.request.Request(url, data=data, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Referer': 'https://music.163.com',
            'Content-Type': 'application/x-www-form-urlencoded'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            result = json.loads(resp.read().decode('utf-8', 'replace'))
        key = 'songs' if stype == 1 else 'mvs'
        items = (result.get('result') or {}).get(key) or []
        if items:
            return items[0].get('id')
    except Exception as e:
        log(f'  netease search error [{query}]: {e}')
    return None


def search_qq_mid(name, artist=''):
    """QQ 音乐 smartbox 搜索，返回 mid 或 None（免登录）。"""
    try:
        kw = f'{name} {artist}'.strip()
        url = ('https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg?is_xml=0&key='
               + urllib.parse.quote(kw)
               + '&g_tk=5381&format=json&inCharset=utf-8&outCharset=utf-8'
                 '&notice=0&platform=yqq&needNewCode=1&uin=0')
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0', 'Referer': 'https://y.qq.com/'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode('utf-8', 'ignore')
        d = json.loads(raw)
        for s in ((d.get('data') or {}).get('song') or {}).get('itemlist', []) or []:
            if s.get('name') == name or name in (s.get('name') or ''):
                return s.get('mid')
    except Exception as e:
        log(f'  qq smartbox error [{name}]: {e}')
    return None


# ---------------------------------------------------------------------------
# 通道
# ---------------------------------------------------------------------------
def query_variants(name, artist):
    vs = []
    if artist:
        vs.append(f'{artist} {name}')
        vs.append(f'{name} {artist}')
    vs.append(name)
    vs.append(f'{name} 现场')
    vs.append(f'{name} MV')
    seen, out = set(), []
    for q in vs:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out


def mark_bili_limited():
    global BILI_COOLDOWN_UNTIL, BILI_412_COUNT
    BILI_412_COUNT += 1
    cool = 180 * (2 ** min(BILI_412_COUNT - 1, 3))   # 180 -> 360 -> 720 -> 1440
    BILI_COOLDOWN_UNTIL = max(BILI_COOLDOWN_UNTIL, time.time() + cool)
    log(f'  !! B 站 412 命中第 {BILI_412_COUNT} 次，冷却 {cool}s')


def reset_bili_412():
    global BILI_412_COUNT
    BILI_412_COUNT = 0


def sleep_until_bili_ready():
    wait = BILI_COOLDOWN_UNTIL - time.time()
    if wait > 0:
        w = min(wait, CFG['MAX_COOLDOWN_S'])
        log(f'  B 站冷却中，等待 {int(w)}s ...')
        time.sleep(w)


def try_netease_song(song, stem):
    name, artist = song['name'], song.get('artist', '')
    cands = []
    if song.get('netease_id'):
        cands.append(song['netease_id'])
    else:
        for q in query_variants(name, artist):
            sid = search_netease(q, 1)
            if sid and sid not in cands:
                cands.append(sid)
                break
    for sid in cands:
        if attempt(stem, f'https://music.163.com/song?id={sid}'):
            return True, f'netease song {sid}'
        time.sleep(1)
    return False, ''


def try_qq_music(song, stem):
    if not CFG['COOKIE_ARGS']:
        return False, ''
    mid = search_qq_mid(song['name'], song.get('artist', ''))
    if not mid:
        return False, ''
    if attempt(stem, f'https://y.qq.com/n/ryqq/songDetail/{mid}'):
        return True, f'qqmusic {mid}'
    return False, ''


def try_bilibili_search(name, stem):
    """返回 'OK' / 'RATELIMIT' / ''。"""
    for q in [name] + ([f'{name} 纯音乐'] if '纯音乐' not in name else []):
        for dev in ('android', 'iphone', 'tv'):
            if BILI_COOLDOWN_UNTIL > time.time():
                return 'RATELIMIT'
            time.sleep(random.uniform(2, 4))
            r = run_yt_dlp(f'bilisearch1:{q}', stem, dev)
            combined = ((r.stdout or '') + (r.stderr or ''))
            if '412' in combined or 'Precondition Failed' in combined:
                mark_bili_limited()
                return 'RATELIMIT'
            if 'unable to extract' in combined.lower():
                continue
            time.sleep(1)
            finalize(stem)
            if file_ok(stem):
                reset_bili_412()
                return 'OK'
            cleanup_stem(stem)
            return ''
    return ''


def try_netease_mv(song, stem):
    for q in query_variants(song['name'], song.get('artist', '')):
        mid = search_netease(q, 100)
        if mid and attempt(stem, f'https://music.163.com/mv?id={mid}'):
            return True, f'netease mv {mid}'
        time.sleep(1)
    return False, ''


def download_one(song):
    name, artist = song['name'], song.get('artist', '')
    stem = sanitize_stem(f'{name}-{artist}' if artist else name)
    if file_ok(stem):
        return 'SKIP', 'already exists'
    cleanup_stem(stem)

    ok, why = try_netease_song(song, stem)
    if ok:
        return 'OK', why

    ok, why = try_qq_music(song, stem)
    if ok:
        return 'OK', why

    res = try_bilibili_search(name, stem)
    if res == 'OK':
        return 'OK', 'bilibili search'
    bili_limited = (res == 'RATELIMIT')

    # B 站被限流也不影响网易云 MV 通道，继续试
    ok, why = try_netease_mv(song, stem)
    if ok:
        return 'OK', why

    if bili_limited:
        return 'DEFER', 'bilibili 412'
    return 'FAIL', 'all sources exhausted'


# ---------------------------------------------------------------------------
def load_songs(path):
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get('songs') or []
    out = []
    for item in data:
        if isinstance(item, str):
            out.append({'name': item.strip(), 'artist': ''})
            continue
        name = (item.get('name') or item.get('title') or '').strip()
        if not name:
            continue
        out.append({
            'name': name,
            'artist': (item.get('artist') or '').strip(),
            'netease_id': item.get('netease_id') or item.get('id'),
            'mv_id': item.get('mv_id'),
        })
    return out


def key_of(song):
    return f"{song['name'].strip()} - {song.get('artist', '').strip()}"


def setup_paths(args):
    CFG['OUT'] = os.path.abspath(args.out)
    CFG['WORK'] = os.path.abspath(args.work)
    os.makedirs(CFG['OUT'], exist_ok=True)
    os.makedirs(CFG['WORK'], exist_ok=True)
    CFG['LOG'] = os.path.join(CFG['WORK'], 'music_download.log')
    CFG['MIN_SIZE_MB'] = args.min_size_mb
    CFG['MIN_DURATION_S'] = args.min_duration
    CFG['MAX_COOLDOWN_S'] = args.max_cooldown
    CFG['TIMEOUT_S'] = args.timeout
    CFG['PYTHON'] = args.python or sys.executable

    if args.ffmpeg_dir:
        CFG['FFDIR'] = os.path.abspath(args.ffmpeg_dir)
    else:
        w = shutil.which('ffmpeg')
        CFG['FFDIR'] = os.path.dirname(w) if w else ''
    if CFG['FFDIR']:
        ff = os.path.join(CFG['FFDIR'], 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        fp = os.path.join(CFG['FFDIR'], 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        CFG['FFMPEG'] = ff if os.path.exists(ff) else (shutil.which('ffmpeg') or 'ffmpeg')
        CFG['FFPROBE'] = fp if os.path.exists(fp) else (shutil.which('ffprobe') or 'ffprobe')
    else:
        CFG['FFMPEG'] = shutil.which('ffmpeg') or 'ffmpeg'
        CFG['FFPROBE'] = shutil.which('ffprobe') or 'ffprobe'

    cookie_args = []
    if args.cookies:
        cookie_args = ['--cookies', os.path.abspath(args.cookies)]
    elif args.cookies_from_browser:
        cookie_args = ['--cookies-from-browser', args.cookies_from_browser]
    CFG['COOKIE_ARGS'] = cookie_args


def main():
    ap = argparse.ArgumentParser(
        description='单曲清单多通道下载器：网易云 song -> QQ 音乐 -> B站搜索 -> 网易云 MV')
    ap.add_argument('--list', required=True, help='歌曲清单 JSON（name/artist/netease_id）')
    ap.add_argument('--out', required=True, help='输出目录（mp3 落盘处）')
    ap.add_argument('--work', default='.', help='日志/失败清单目录（默认当前目录）')
    ap.add_argument('--limit', type=int, default=0, help='只处理前 N 首（探针用，0=全部）')
    ap.add_argument('--only-failed', action='store_true', help='只重跑上次失败清单里的歌')
    ap.add_argument('--min-size-mb', type=float, default=1.0, help='完整单曲最小体积 MB（默认 1.0）')
    ap.add_argument('--min-duration', type=int, default=0, help='完整单曲最小时长秒（默认 0；防试听建议 100）')
    ap.add_argument('--python', default='', help='跑 yt-dlp 的解释器（默认当前 sys.executable）')
    ap.add_argument('--ffmpeg-dir', default='', help='含 ffmpeg/ffprobe 的目录（默认 PATH）')
    ap.add_argument('--cookies', default='', help='Netscape cookies.txt（QQ 音乐用）')
    ap.add_argument('--cookies-from-browser', default='', help='从浏览器读 cookie，如 chrome / edge')
    ap.add_argument('--max-cooldown', type=int, default=300, help='单次 B站 412 冷却最长等待秒（默认 300）')
    ap.add_argument('--timeout', type=int, default=240, help='单次 yt-dlp 超时秒（默认 240）')
    ap.add_argument('--sleep', type=float, default=2.0, help='每首歌之间的间隔秒（默认 2）')
    args = ap.parse_args()

    setup_paths(args)
    songs = load_songs(args.list)
    failed_file = os.path.join(CFG['WORK'], 'music_download_failed.json')

    if args.only_failed:
        if not os.path.exists(failed_file):
            print('没有失败清单，无需重跑:', failed_file)
            return
        with open(failed_file, 'r', encoding='utf-8') as f:
            failed = json.load(f)
        keys = {key_of(x) for x in failed}
        songs = [s for s in songs if key_of(s) in keys]
        log(f'--only-failed: 取失败清单中 {len(songs)} 首')

    if args.limit and args.limit > 0:
        songs = songs[:args.limit]

    log('=' * 60)
    log(f'START 共 {len(songs)} 首 | out={CFG["OUT"]} | min_size={CFG["MIN_SIZE_MB"]}MB min_dur={CFG["MIN_DURATION_S"]}s')
    log(f'ffmpeg={CFG["FFMPEG"]} | python={CFG["PYTHON"]} | cookies={bool(CFG["COOKIE_ARGS"])}')
    log('=' * 60)

    ok = skip = fail = defer = 0
    still_failed = []

    for i, song in enumerate(songs, 1):
        log(f'[{i}/{len(songs)}] {song["name"]} - {song.get("artist", "")}')
        try:
            status, source = download_one(song)
        except Exception as e:
            status, source = 'FAIL', f'exception: {e}'

        stem = sanitize_stem(f'{song["name"]}-{song.get("artist","")}' if song.get('artist') else song['name'])
        target = os.path.join(CFG['OUT'], stem + '.mp3')
        sz = ''
        if os.path.exists(target):
            sz = f' ({os.path.getsize(target) / 1048576:.1f}MB)'
        log(f'  -> {status} | {source}{sz}')

        if status == 'OK':
            ok += 1
        elif status == 'SKIP':
            skip += 1
        else:
            fail += 1
            if status == 'DEFER':
                defer += 1
            still_failed.append({'name': song['name'], 'artist': song.get('artist', ''),
                                 'status': status, 'reason': source})

        with open(failed_file, 'w', encoding='utf-8') as f:
            json.dump(still_failed, f, ensure_ascii=False, indent=2)

        if args.sleep > 0 and i < len(songs):
            time.sleep(args.sleep)

    log('=' * 60)
    log(f'SUMMARY  Total={len(songs)}  OK={ok}  SKIP={skip}  FAIL={fail}  (DEFER={defer})')
    log(f'failed -> {failed_file} ({len(still_failed)} 首)')
    log('=' * 60)


if __name__ == '__main__':
    main()
