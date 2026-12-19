#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
B 站分 P 合集 / 多 BV 整段下载器（工作流 B）

两种模式：
  --bvid <BV>             分 P 合集：每个分 P 一首，输出 <prefix><idx:03d>_<曲名>.mp3
  --bvids <BV1,BV2>       多个单视频：每个 BV 整段一首，输出 <清洗后的视频标题>.mp3

特性：
  - --probe-only 只调 view API 抓分 P 清单（page/part/duration）→ <work>/_<bvid>_titles.tsv
  - 断点续跑：目标 mp3 已存在且 >= min-size-mb 即 SKIP
  - 单曲重试 3 次；失败不中断整批
  - 每首结果写 <work>/<bvid|bili_single>_result.json（file/status/duration_sec/kbps/size_mb）
  - 中间产物用 os.rename 移入 _trash（不使用 os.remove）

用法：
  python bili_playlist.py --bvid BV1yYXrBxEXF --probe-only --work .
  python bili_playlist.py --bvid BV1yYXrBxEXF --out ./凡人修仙传BGM --prefix FR --work .
  python bili_playlist.py --bvid BV1yYXrBxEXF --out ./out --prefix FR --only 1,2
  python bili_playlist.py --bvids BV1HM4y147Vs,BV1UVmwBMEYd --out ./_source_audio --work .
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

INVALID = re.compile(r'[\\/:*?"<>|\r\n\t]')
BVID_RE = re.compile(r'^BV[0-9A-Za-z]{10}$')

CFG = {
    'PYTHON': sys.executable,
    'FFDIR': '',
    'FFMPEG': 'ffmpeg',
    'FFPROBE': 'ffprobe',
    'OUT': '.',
    'WORK': '.',
    'TMP': '',
    'PREFIX': 'B',
    'MIN_SIZE_MB': 0.5,
    'TIMEOUT_S': 300,
    'QUALITY': '192K',
    'LOG': 'bili_playlist.log',
}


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


def safe_move(path):
    if not path or not os.path.exists(path):
        return
    trash = os.path.join(CFG['OUT'], '_trash')
    try:
        os.makedirs(trash, exist_ok=True)
        dst = os.path.join(trash, f'{int(time.time() * 1000)}_{os.path.basename(path)}')
        os.rename(path, dst)
    except OSError:
        pass


def probe(path):
    """返回 (duration_sec, kbps)。"""
    try:
        r = subprocess.run(
            [CFG['FFPROBE'], '-v', 'error', '-show_entries', 'format=duration,bit_rate',
             '-of', 'json', path],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        d = json.loads(r.stdout or '{}').get('format', {})
        return round(float(d.get('duration', 0) or 0), 1), int(d.get('bit_rate', 0) or 0) // 1000
    except Exception:
        return 0.0, 0


def clean_title(raw, raw_mode=False):
    s = (raw or '').strip()
    if not raw_mode:
        # 「合集名 p01 卷壹01 凤鸣榣山」→ 取 pNN 之后
        m = re.search(r'\bp\d+\s+(.+)$', s)
        if m:
            s = m.group(1).strip()
        # 去尾部 " - 歌手/作者"
        s = re.sub(r'\s+-\s+[^-]+$', '', s)
        # 去编号前缀
        s = re.sub(r'^\d+[\.、\s]+', '', s)
        s = re.sub(r'^卷[一二三四壹贰叁肆]\s*\d+\s*', '', s)
        s = s.strip(' 《》「」【】')
        # 超长简介：取最后一个书名号内容，或截断
        if len(s) > 40:
            inner = re.findall(r'《([^》]+)》', s)
            s = inner[-1] if inner else s[:38]
    s = INVALID.sub('', s).strip()
    return s or 'track'


# ---------------------------------------------------------------------------
# B 站 API
# ---------------------------------------------------------------------------
def fetch_view(bvid):
    url = f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}'
    req = urllib.request.Request(url, headers={
        'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                       '(KHTML, like Gecko) Chrome/120.0 Safari/537.36'),
        'Referer': 'https://www.bilibili.com/'})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode('utf-8', 'replace'))
    if d.get('code') != 0:
        raise RuntimeError(f"bilibili api error: {d.get('message')} ({d.get('code')})")
    return d.get('data') or {}


def fetch_pages(bvid):
    data = fetch_view(bvid)
    pages = []
    for p in data.get('pages') or []:
        pages.append({
            'idx': int(p.get('page', 0)),
            'part': (p.get('part') or '').strip(),
            'duration': float(p.get('duration', 0) or 0),
        })
    return (data.get('title') or bvid).strip(), pages


# ---------------------------------------------------------------------------
# yt-dlp
# ---------------------------------------------------------------------------
def run_yt_dlp(url, stem_path, playlist_index=None):
    cmd = [CFG['PYTHON'], '-m', 'yt_dlp', '-f', 'bestaudio/best',
           '--extract-audio', '--audio-format', 'mp3', '--audio-quality', CFG['QUALITY'],
           '-o', stem_path + '.%(ext)s', url,
           '--no-playlist', '--no-update', '--socket-timeout', '30',
           '--extractor-args', 'bilibili:device=android']
    if playlist_index is not None:
        cmd += ['--playlist-items', str(playlist_index)]
    if CFG['FFDIR']:
        cmd += ['--ffmpeg-location', CFG['FFDIR']]
    try:
        return subprocess.run(cmd, cwd=os.path.dirname(stem_path) or '.',
                              capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=CFG['TIMEOUT_S'])
    except subprocess.TimeoutExpired:
        class _R:
            stdout = ''
            stderr = 'TIMEOUT'
        return _R()


def download_to(url, stem_path, playlist_index=None, attempts=3):
    """下到 stem_path(+.mp3)。成功返回 (ok, tail)。清理同名残留用 safe_move。"""
    out_mp3 = stem_path + '.mp3'
    for p in glob.glob(stem_path + '.*'):
        safe_move(p)
    tail = ''
    for k in range(attempts):
        r = run_yt_dlp(url, stem_path, playlist_index)
        tail = ((r.stdout or '') + (r.stderr or ''))[-300:]
        if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
            return True, tail
        if k < attempts - 1:
            time.sleep(4)
    return False, tail


# ---------------------------------------------------------------------------
# 模式 1：分 P 合集
# ---------------------------------------------------------------------------
def run_playlist(bvid, args):
    title, pages = fetch_pages(bvid)
    tsv = os.path.join(CFG['WORK'], f'_{bvid}_titles.tsv')
    with open(tsv, 'w', encoding='utf-8') as f:
        for p in pages:
            f.write(f'{p["idx"]}\t{p["part"]}\t{p["duration"]:.0f}\n')
    log(f'--- {bvid} | {title} | {len(pages)} P -> {tsv} ---')
    for p in pages[:20]:
        log(f'  P{p["idx"]:>3}  {p["duration"]:>5.0f}s  {p["part"][:60]}')
    if len(pages) > 20:
        log(f'  ... 其余 {len(pages) - 20} P 见 TSV')

    if args.probe_only:
        return

    only = None
    if args.only:
        only = {int(x) for x in args.only.replace(' ', '').split(',') if x.strip()}
    result_file = os.path.join(CFG['WORK'], f'{bvid}_result.json')
    results = []
    total = len([p for p in pages if (only is None or p['idx'] in only)])

    for n, p in enumerate(pages, 1):
        if only is not None and p['idx'] not in only:
            continue
        tag = f'{CFG["PREFIX"]}{p["idx"]:03d}'
        name = clean_title(p['part'], args.raw_title)
        target = os.path.join(CFG['OUT'], f'{tag}_{name}.mp3')

        if args.skip_short > 0 and 0 < p['duration'] < args.skip_short:
            log(f'  SKIP {tag} {name} (duration {p["duration"]:.0f}s < {args.skip_short}s)')
            continue
        if os.path.exists(target) and os.path.getsize(target) / 1048576 >= CFG['MIN_SIZE_MB']:
            dur, kbps = probe(target)
            results.append(dict(idx=p['idx'], tag=tag, name=name, status='skip',
                                file=os.path.basename(target), duration_sec=dur, kbps=kbps,
                                size_mb=round(os.path.getsize(target) / 1048576, 2)))
            log(f'  SKIP {tag}_{name}.mp3')
        else:
            os.makedirs(CFG['TMP'], exist_ok=True)
            stem_path = os.path.join(CFG['TMP'], tag)
            url = f'https://www.bilibili.com/video/{bvid}/?p={p["idx"]}'
            ok, tail = download_to(url, stem_path, playlist_index=p['idx'])
            made = stem_path + '.mp3'
            if ok and os.path.exists(made):
                os.makedirs(CFG['OUT'], exist_ok=True)
                os.rename(made, target)
                dur, kbps = probe(target)
                sz = round(os.path.getsize(target) / 1048576, 2)
                results.append(dict(idx=p['idx'], tag=tag, name=name, status='ok',
                                    file=os.path.basename(target), duration_sec=dur,
                                    kbps=kbps, size_mb=sz))
                log(f'  OK  {tag}_{name}.mp3  {dur:.0f}s  {sz:.2f}MB  {kbps}kbps')
            else:
                results.append(dict(idx=p['idx'], tag=tag, name=name, status='fail', err=tail))
                log(f'  FAIL {tag} {name}: {tail[-120:]}')

        if n % 10 == 0 or n == len(pages):
            done = sum(1 for r in results if r['status'] in ('ok', 'skip'))
            log(f'--- 进度 {done}/{total} ---')
        with open(result_file, 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        time.sleep(args.sleep)

    ok = sum(1 for r in results if r['status'] in ('ok', 'skip'))
    fail = sum(1 for r in results if r['status'] == 'fail')
    log(f'=== DONE {bvid}: 就位 {ok}/{len(results)}，失败 {fail} -> {result_file} ===')


# ---------------------------------------------------------------------------
# 模式 2：多个 BV 整段
# ---------------------------------------------------------------------------
def run_single_bvids(bvids, args):
    results = []
    for n, bvid in enumerate(bvids, 1):
        try:
            data = fetch_view(bvid)
            title = (data.get('title') or bvid).strip()
        except Exception as e:
            log(f'[{n}/{len(bvids)}] {bvid} API FAIL: {e}')
            continue
        name = clean_title(title, args.raw_title)
        target = os.path.join(CFG['OUT'], f'{name}.mp3')
        if os.path.exists(target) and os.path.getsize(target) / 1048576 >= CFG['MIN_SIZE_MB']:
            dur, kbps = probe(target)
            results.append(dict(bvid=bvid, name=name, status='skip', file=os.path.basename(target),
                                duration_sec=dur, kbps=kbps,
                                size_mb=round(os.path.getsize(target) / 1048576, 2)))
            log(f'[{n}/{len(bvids)}] SKIP {name}.mp3')
        else:
            os.makedirs(CFG['TMP'], exist_ok=True)
            stem_path = os.path.join(CFG['TMP'], bvid)
            ok, tail = download_to(f'https://www.bilibili.com/video/{bvid}/', stem_path)
            made = stem_path + '.mp3'
            if ok and os.path.exists(made):
                os.makedirs(CFG['OUT'], exist_ok=True)
                os.rename(made, target)
                dur, kbps = probe(target)
                sz = round(os.path.getsize(target) / 1048576, 2)
                results.append(dict(bvid=bvid, name=name, status='ok', file=os.path.basename(target),
                                    duration_sec=dur, kbps=kbps, size_mb=sz))
                log(f'[{n}/{len(bvids)}] OK  {name}.mp3  {dur:.0f}s  {sz:.2f}MB  {kbps}kbps')
            else:
                results.append(dict(bvid=bvid, name=name, status='fail', err=tail))
                log(f'[{n}/{len(bvids)}] FAIL {bvid} {name}: {tail[-120:]}')
        with open(os.path.join(CFG['WORK'], 'bili_single_result.json'), 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        time.sleep(args.sleep)

    ok = sum(1 for r in results if r['status'] in ('ok', 'skip'))
    log(f'=== DONE: 就位 {ok}/{len(results)} ===')


def setup(args):
    CFG['OUT'] = os.path.abspath(args.out)
    CFG['WORK'] = os.path.abspath(args.work)
    os.makedirs(CFG['WORK'], exist_ok=True)
    os.makedirs(CFG['OUT'], exist_ok=True)
    CFG['TMP'] = os.path.join(CFG['WORK'], '_bili_dl')
    CFG['LOG'] = os.path.join(CFG['WORK'], 'bili_playlist.log')
    CFG['PREFIX'] = args.prefix
    CFG['MIN_SIZE_MB'] = args.min_size_mb
    CFG['TIMEOUT_S'] = args.timeout
    CFG['QUALITY'] = args.quality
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


def main():
    ap = argparse.ArgumentParser(description='B 站分 P 合集 / 多 BV 整段下载器')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--bvid', help='分 P 合集 BV 号（每 P 一首）')
    g.add_argument('--bvids', help='多个 BV 号，逗号分隔（每个整段一首）')
    ap.add_argument('--out', default='./out', help='输出目录')
    ap.add_argument('--work', default='.', help='日志/清单/临时目录（默认当前目录）')
    ap.add_argument('--prefix', default='B', help='分 P 模式下文件编号前缀（如 FR / GJ）')
    ap.add_argument('--probe-only', action='store_true', help='只抓分 P 清单，不下载')
    ap.add_argument('--only', default='', help='只下指定分 P，如 1,2,5（探针用）')
    ap.add_argument('--skip-short', type=float, default=0, help='跳过短于 N 秒的分 P（0=不跳）')
    ap.add_argument('--min-size-mb', type=float, default=0.5, help='已存在文件的合格体积阈值（默认 0.5）')
    ap.add_argument('--quality', default='192K', help='MP3 码率，如 192K（0=最佳 VBR）')
    ap.add_argument('--raw-title', action='store_true', help='用分 P 原题作文件名，仅清非法字符')
    ap.add_argument('--python', default='', help='跑 yt-dlp 的解释器（默认当前 sys.executable）')
    ap.add_argument('--ffmpeg-dir', default='', help='含 ffmpeg/ffprobe 的目录（默认 PATH）')
    ap.add_argument('--timeout', type=int, default=300, help='单次 yt-dlp 超时秒（默认 300）')
    ap.add_argument('--sleep', type=float, default=1.0, help='每首间隔秒（默认 1）')
    args = ap.parse_args()

    setup(args)

    if args.bvid:
        if not BVID_RE.match(args.bvid):
            print(f'BV 号格式可疑: {args.bvid}')
        run_playlist(args.bvid, args)
    else:
        bvids = [x.strip() for x in args.bvids.split(',') if x.strip()]
        run_single_bvids(bvids, args)


if __name__ == '__main__':
    main()
