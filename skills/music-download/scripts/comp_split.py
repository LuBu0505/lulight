#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
整段合辑切分为单曲 + 淡入淡出 + 响度归一化（工作流 C）

切分边界来源（二选一）：
  --marks-file marks.tsv    每行 `start秒 <TAB> end秒 <TAB> 输出文件名`
  --marks "0-134:B01_x.mp3;134-380:B02_y.mp3"
  --detect-silence          ffmpeg silencedetect 找曲间静音，自动生成边界
                            （--silence-noise -42dB --silence-dur 2 --min-track-sec 20）

后处理：
  --fade-in 2 --fade-out 3  每首淡入淡出秒数（默认 2 / 3，0 关闭）
  --loudnorm -23            统一 EBU R128 响度（--loudnorm-tp -2 --loudnorm-lra 7）
  --loudnorm-only           不对源切分，只对 out-dir 里现有 mp3 做响度归一化

幂等 / 断点：
  目标 mp3 已存在且 > --min-size-mb 即 SKIP
  响度阶段完成后写 out-dir/_normalized.flag；原版备份进 out-dir/_trash/
  失败产物 rename 进 _trash（不使用 os.remove）

用法：
  python comp_split.py --src full.mp3 --out-dir ./out --marks-file marks.tsv --dry-run
  python comp_split.py --src full.mp3 --out-dir ./out --marks-file marks.tsv
  python comp_split.py --src wuna.mp3 --out-dir ./out --detect-silence --auto-prefix A
  python comp_split.py --src full.mp3 --out-dir ./out --marks-file marks.tsv --loudnorm -23
  python comp_split.py --out-dir ./out --loudnorm-only --loudnorm -23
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

CFG = {
    'FFMPEG': 'ffmpeg',
    'FFPROBE': 'ffprobe',
    'OUT': '.',
    'TRASH': '',
    'BITRATE': '192k',
    'MIN_SIZE_MB': 0.2,
    'LOG_FILE': None,
}


def log(msg):
    line = f'[{time.strftime("%H:%M:%S")}] {msg}'
    print(line, flush=True)
    if CFG['LOG_FILE']:
        try:
            with open(CFG['LOG_FILE'], 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except OSError:
            pass


def safe_move(path):
    if not path or not os.path.exists(path):
        return
    os.makedirs(CFG['TRASH'], exist_ok=True)
    dst = os.path.join(CFG['TRASH'], f'{int(time.time() * 1000)}_{os.path.basename(path)}')
    try:
        os.rename(path, dst)
    except OSError:
        pass


def probe_duration(path):
    try:
        r = subprocess.run(
            [CFG['FFPROBE'], '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', path],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        return float((r.stdout or '0').strip() or 0)
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# 边界来源
# ---------------------------------------------------------------------------
def parse_marks_file(path):
    rows = []
    with open(path, 'r', encoding='utf-8-sig') as f:
        for raw in f:
            line = raw.rstrip('\r\n')
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            parts = line.split('\t') if '\t' in line else line.split('|')
            if len(parts) < 2:
                parts = line.split()
            if len(parts) < 2:
                continue
            try:
                start = float(parts[0].strip())
                end = float(parts[1].strip())
            except ValueError:
                continue
            name = parts[2].strip() if len(parts) > 2 and parts[2].strip() else None
            rows.append({'start': start, 'end': end, 'name': name})
    return rows


def parse_marks_inline(s):
    rows = []
    for seg in [x.strip() for x in s.split(';') if x.strip()]:
        if ':' in seg:
            span, name = seg.split(':', 1)
            name = name.strip() or None
        else:
            span, name = seg, None
        if '-' not in span:
            continue
        a, b = span.split('-', 1)
        try:
            rows.append({'start': float(a), 'end': float(b), 'name': name})
        except ValueError:
            continue
    return rows


def detect_silences(src, noise, dur_s):
    """返回 [(silence_start, silence_end), ...]"""
    cmd = [CFG['FFMPEG'], '-hide_banner', '-i', src,
           '-af', f'silencedetect=noise={noise}:d={dur_s}', '-f', 'null', '-']
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=1800)
    text = (r.stderr or '') + (r.stdout or '')
    starts = [float(m) for m in re.findall(r'silence_start:\s*([0-9.]+)', text)]
    ends = [float(m) for m in re.findall(r'silence_end:\s*([0-9.]+)', text)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        out.append((s, e))
    return out


def tracks_from_silences(silences, total, min_track):
    """相邻静音之间当一首：track = [上一静音 end, 本静音 start]。"""
    tracks = []
    prev_end = 0.0
    for s, e in silences:
        if s - prev_end >= min_track:
            tracks.append((prev_end, s))
        prev_end = e if (e is not None and e > prev_end) else s
    if total - prev_end >= min_track:
        tracks.append((prev_end, total))
    return tracks


# ---------------------------------------------------------------------------
# 切分 / 响度
# ---------------------------------------------------------------------------
def cut_one(src, start, end, out_name, fade_in, fade_out, bitrate):
    out_path = os.path.join(CFG['OUT'], out_name)
    if os.path.exists(out_path) and os.path.getsize(out_path) / 1048576 >= CFG['MIN_SIZE_MB']:
        log(f'  SKIP {out_name}')
        return True
    dur = max(end - start, 5.0)
    fi = min(fade_in, dur / 4.0)
    fo = min(fade_out, dur / 4.0)
    filters = []
    if fi > 0:
        filters.append(f'afade=t=in:st=0:d={fi:.2f}')
    if fo > 0:
        filters.append(f'afade=t=out:st={max(dur - fo, 0):.2f}:d={fo:.2f}')

    cmd = [CFG['FFMPEG'], '-hide_banner', '-loglevel', 'error',
           '-ss', f'{start:.3f}', '-i', src, '-t', f'{dur:.3f}']
    if filters:
        cmd += ['-af', ','.join(filters)]
    cmd += ['-c:a', 'libmp3lame', '-b:a', bitrate, '-ar', '44100', '-ac', '2', '-y', out_path]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=600)
    sz = os.path.getsize(out_path) / 1048576 if os.path.exists(out_path) else 0
    if sz >= CFG['MIN_SIZE_MB']:
        log(f'  CUT OK {out_name}  {dur / 60:.2f}min  {sz:.2f}MB')
        return True
    if sz > 0:
        log(f'  CUT FAIL {out_name}: too small ({sz:.2f}MB < {CFG["MIN_SIZE_MB"]}MB)')
    else:
        log(f'  CUT FAIL {out_name}: {(r.stderr or "")[-200:]}')
    safe_move(out_path)
    return False


def normalize_dir(i_lufs, tp, lra, bitrate):
    flag = os.path.join(CFG['OUT'], '_normalized.flag')
    if os.path.exists(flag):
        log(f'响度归一化已完成（{flag} 存在），跳过')
        return
    files = sorted(glob.glob(os.path.join(CFG['OUT'], '*.mp3')))
    if not files:
        log('out-dir 没有 mp3 可归一化')
        return
    for leftover in glob.glob(os.path.join(CFG['OUT'], '_norm_*.mp3')):
        safe_move(leftover)

    log(f'--- 统一响度 left I={i_lufs} TP={tp} LRA={lra}（{len(files)} 首，约 20s/首）---')
    done = skipped = failed = 0
    for n, p in enumerate(files, 1):
        base = os.path.basename(p)
        # 断点：_trash 中已有该曲原版备份 => 已归一化过
        if glob.glob(os.path.join(CFG['TRASH'], f'*_{base}')):
            skipped += 1
            continue
        tmp = os.path.join(CFG['OUT'], '_norm_' + base)
        cmd = [CFG['FFMPEG'], '-hide_banner', '-loglevel', 'error', '-i', p,
               '-af', f'loudnorm=I={i_lufs}:TP={tp}:LRA={lra}',
               '-c:a', 'libmp3lame', '-b:a', bitrate, '-ar', '44100', '-ac', '2', '-y', tmp]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=600)
        if os.path.exists(tmp) and os.path.getsize(tmp) / 1048576 >= CFG['MIN_SIZE_MB']:
            safe_move(p)            # 原版备份到 _trash
            os.rename(tmp, p)
            done += 1
            log(f'  NORM [{n}/{len(files)}] {base}')
        else:
            log(f'  NORM FAIL {base}: {(r.stderr or "")[-200:]}')
            safe_move(tmp)
            failed += 1

    with open(flag, 'w', encoding='utf-8') as f:
        f.write(f'EBU R128 I={i_lufs} LUFS, TP={tp}dB, LRA={lra}\n')
    log(f'--- 响度完成: 新处理 {done} / 跳过 {skipped} / 失败 {failed} ---')


def main():
    ap = argparse.ArgumentParser(description='整段合辑切分 + 淡入淡出 + 响度归一化')
    ap.add_argument('--src', default='', help='源合辑音频（切分模式必需）')
    ap.add_argument('--out-dir', required=True, help='输出目录')
    ap.add_argument('--marks-file', default='', help='时间戳表 TSV: start<TAB>end<TAB>name')
    ap.add_argument('--marks', default='', help='内联边界: "0-134:B01_x.mp3;134-380:B02_y.mp3"')
    ap.add_argument('--detect-silence', action='store_true', help='用 silencedetect 自动找边界')
    ap.add_argument('--silence-noise', default='-42dB', help='静音阈值（默认 -42dB）')
    ap.add_argument('--silence-dur', type=float, default=2.0, help='静音最短时长秒（默认 2）')
    ap.add_argument('--min-track-sec', type=float, default=20.0, help='切出单曲最短秒（默认 20）')
    ap.add_argument('--auto-prefix', default='T', help='自动命名前缀（默认 T → T01.mp3）')
    ap.add_argument('--names-file', default='', help='逐行文件名，覆盖自动命名（配合 --detect-silence）')
    ap.add_argument('--fade-in', type=float, default=2.0, help='淡入秒（默认 2）')
    ap.add_argument('--fade-out', type=float, default=3.0, help='淡出秒（默认 3）')
    ap.add_argument('--bitrate', default='192k', help='MP3 码率（默认 192k）')
    ap.add_argument('--min-size-mb', type=float, default=0.2, help='切出单曲最小体积 MB（默认 0.2）')
    ap.add_argument('--loudnorm', type=float, default=0, help='响度目标 LUFS，如 -23（0=关闭）')
    ap.add_argument('--loudnorm-tp', type=float, default=-2.0, help='真峰值上限 dBTP（默认 -2）')
    ap.add_argument('--loudnorm-lra', type=float, default=7.0, help='响度范围 LRA（默认 7）')
    ap.add_argument('--loudnorm-only', action='store_true', help='跳过切分，只对 out-dir 现有 mp3 归一化')
    ap.add_argument('--dry-run', action='store_true', help='只打印切分计划，不执行')
    ap.add_argument('--ffmpeg-dir', default='', help='含 ffmpeg/ffprobe 的目录（默认 PATH）')
    args = ap.parse_args()

    CFG['OUT'] = os.path.abspath(args.out_dir)
    os.makedirs(CFG['OUT'], exist_ok=True)
    CFG['TRASH'] = os.path.join(CFG['OUT'], '_trash')
    CFG['BITRATE'] = args.bitrate
    CFG['MIN_SIZE_MB'] = args.min_size_mb
    CFG['LOG_FILE'] = os.path.join(CFG['OUT'], 'comp_split.log')

    if args.ffmpeg_dir:
        d = os.path.abspath(args.ffmpeg_dir)
        ff = os.path.join(d, 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        fp = os.path.join(d, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        CFG['FFMPEG'] = ff if os.path.exists(ff) else (shutil.which('ffmpeg') or 'ffmpeg')
        CFG['FFPROBE'] = fp if os.path.exists(fp) else (shutil.which('ffprobe') or 'ffprobe')
    else:
        CFG['FFMPEG'] = shutil.which('ffmpeg') or 'ffmpeg'
        CFG['FFPROBE'] = shutil.which('ffprobe') or 'ffprobe'

    log(f'=== comp_split START | out={CFG["OUT"]} | ffmpeg={CFG["FFMPEG"]} ===')

    if not args.loudnorm_only:
        if not args.src or not os.path.exists(args.src):
            ap.error('需要 --src <存在的合辑音频>（或使用 --loudnorm-only）')

        rows = []
        if args.marks_file:
            rows = parse_marks_file(args.marks_file)
        elif args.marks:
            rows = parse_marks_inline(args.marks)
        elif args.detect_silence:
            total = probe_duration(args.src)
            if total <= 0:
                ap.error('无法读取源音频时长，检查 --src / ffprobe')
            log(f'--- silencedetect noise={args.silence_noise} d={args.silence_dur}s (total {total:.1f}s) ---')
            sil = detect_silences(args.src, args.silence_noise, args.silence_dur)
            for s, e in sil:
                log(f'  silence {s:.3f} -> {e if e is not None else "EOF"}')
            tracks = tracks_from_silences(sil, total, args.min_track_sec)
            rows = [{'start': a, 'end': b, 'name': None} for a, b in tracks]

        if not rows:
            ap.error('没有切分边界：给 --marks-file / --marks / --detect-silence 之一')

        names = []
        if args.names_file and os.path.exists(args.names_file):
            with open(args.names_file, 'r', encoding='utf-8-sig') as f:
                names = [x.strip() for x in f if x.strip()]

        for i, r in enumerate(rows):
            if not r['name']:
                r['name'] = names[i] if i < len(names) else f'{args.auto_prefix}{i + 1:02d}.mp3'
            if not r['name'].lower().endswith('.mp3'):
                r['name'] += '.mp3'
            if r['end'] <= r['start']:
                log(f'  !! 跳过非法区间 {r}')

        log(f'--- 计划切分 {len(rows)} 首 ---')
        for r in rows:
            log(f'  [{r["start"]:8.2f} -> {r["end"]:8.2f}] {r["end"] - r["start"]:7.1f}s  {r["name"]}')

        if args.dry_run:
            log('--- dry-run，未执行 ---')
            return

        for r in rows:
            if r['end'] <= r['start']:
                continue
            cut_one(args.src, r['start'], r['end'], r['name'],
                    args.fade_in, args.fade_out, args.bitrate)

    if args.loudnorm != 0:
        normalize_dir(args.loudnorm, args.loudnorm_tp, args.loudnorm_lra, args.bitrate)
    elif not args.loudnorm_only:
        log('未指定 --loudnorm，跳过响度归一化')

    log('=== comp_split DONE ===')


if __name__ == '__main__':
    main()
