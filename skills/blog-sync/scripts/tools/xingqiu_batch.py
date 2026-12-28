#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识星球批量同步器：读取有序清单，按批发布，自动跳过账本已发，断点续传。

用法：
  PYTHONUTF8=1 python tools/xingqiu_batch.py --batch-size 50
  PYTHONUTF8=1 python tools/xingqiu_batch.py --start 21 --count 50   # 清单第21~70项
  PYTHONUTF8=1 python tools/xingqiu_batch.py --auto                   # 自动跑完所有剩余（分批处理）

进度文件 outputs/xingqiu/batch_progress.json 记录 done/failed 列表，重试跳过 done。
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs" / "xingqiu"
PENDING = OUT / "pending_657.json"
LEDGER = OUT / "published.json"
PROGRESS = OUT / "batch_progress.json"
PY = sys.executable  # 用当前解释器，避免硬编码本机路径
SYNC = ROOT / "tools" / "xingqiu_sync.py"
COLUMN = "Azure 知识专栏"


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(p, data):
    Path(p).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def publish_one(item, max_retry=1):
    """返回 (status, url, detail)。status: published/failed/skipped"""
    cmd = [PY, str(SYNC), item["url"], "--column", COLUMN]
    for attempt in range(max_retry + 1):
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        status = "unknown"
        url = ""
        for line in out.split("\n"):
            if line.startswith("STATUS:"):
                rest = line.split(":", 1)[1].strip()
                status = rest.split()[0] if rest.split() else "unknown"
                if "URL:" in rest:
                    url = rest.split("URL:", 1)[1].strip()
            if line.startswith("SKIP:"):
                return "skipped", "", line
        if status == "published":
            return "published", url, out.strip().split("\n")[-1]
        if "NOT_LOGGED_IN" in out or "login_timeout" in out:
            return "login_required", "", "登录态失效，需人工扫码"
        if attempt < max_retry:
            time.sleep(20 if "image_failed" in out else 3)
    return "failed", "", out.strip()[-500:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=1, help="清单起始序号(1-based)，默认1")
    ap.add_argument("--count", type=int, default=0, help="本次处理篇数，默认全部剩余")
    ap.add_argument("--batch-size", type=int, default=50, help="每批篇数(日志意义)，默认50")
    ap.add_argument("--auto", action="store_true", help="自动跑完所有剩余")
    ap.add_argument("--retry-failed", action="store_true", help="重试之前失败的文章")
    ap.add_argument("--pause-every", type=int, default=10, help="每发布 N 篇暂停一次防限流（0=不暂停）")
    ap.add_argument("--pause-sec", type=int, default=45, help="限速暂停秒数")
    args = ap.parse_args()

    pending = load_json(PENDING, [])
    ledger = load_json(LEDGER, {})
    ledger_ids = {k for k in ledger if k != "_deprecated"}
    progress = load_json(PROGRESS, {"done": [], "failed": [], "log": []})
    done = set(progress["done"])
    failed = set(progress["failed"])

    # 待处理：清单范围内、不在账本、不在 done、非失败(除非 retry-failed)
    targets = []
    for i, item in enumerate(pending, 1):
        if i < args.start:
            continue
        if item["aid"] in ledger_ids or item["aid"] in done:
            continue
        if item["aid"] in failed and not args.retry_failed:
            continue
        targets.append((i, item))
    if args.count > 0:
        targets = targets[:args.count]

    print(f"待处理 {len(targets)} 篇 (清单范围 start={args.start}, count={args.count or 'all'})", flush=True)
    stats = {"published": 0, "failed": 0, "skipped": 0, "login_required": 0}
    for n, (idx, item) in enumerate(targets, 1):
        print(f"[{n}/{len(targets)}] #{idx} {item['aid']} ...", end=" ", flush=True)
        status, url, detail = publish_one(item)
        print(f"{status} {url}", flush=True)
        stats[status] = stats.get(status, 0) + 1
        if status == "published":
            done.add(item["aid"])
            failed.discard(item["aid"])
        elif status == "skipped":
            done.add(item["aid"])
        elif status == "login_required":
            progress["log"].append({"aid": item["aid"], "idx": idx, "status": status, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
            break
        else:
            failed.add(item["aid"])
        progress["log"].append({"aid": item["aid"], "idx": idx, "status": status, "url": url, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
        progress["done"] = sorted(done)
        progress["failed"] = sorted(failed)
        save_json(PROGRESS, progress)
        # 每 batch-size 篇打印批次小结
        if n % args.batch_size == 0:
            print(f"  --- 批小结 @ {n}: {stats} ---", flush=True)
        # 防图床限流：每 N 篇暂停
        if status == "published" and args.pause_every > 0 and stats["published"] % args.pause_every == 0 and args.pause_sec > 0:
            print(f"  [限速] 已发布 {stats['published']} 篇，暂停 {args.pause_sec}s 后继续...", flush=True)
            time.sleep(args.pause_sec)

    progress["done"] = sorted(done)
    progress["failed"] = sorted(failed)
    save_json(PROGRESS, progress)
    print(f"完成: {stats}", flush=True)
    return 0 if stats.get("login_required", 0) == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
