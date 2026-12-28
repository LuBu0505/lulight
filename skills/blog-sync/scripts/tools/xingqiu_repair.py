#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识星球坏图文章修复器：检测线上占位图并对问题文章执行 --update 重新上传图片。

用法：
  PYTHONUTF8=1 python tools/xingqiu_repair.py                       # 默认读取 batch50_1221_image_issues.json
  PYTHONUTF8=1 python tools/xingqiu_repair.py --issues <json>       # 指定问题清单
  PYTHONUTF8=1 python tools/xingqiu_repair.py --pause 12            # 每篇之间暂停秒数
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs" / "xingqiu"
PY = sys.executable  # 用当前解释器，避免硬编码本机路径
SYNC = ROOT / "tools" / "xingqiu_sync.py"
COLUMN = "Azure 知识专栏"


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(p, data):
    Path(p).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def check_online(page, url: str) -> dict:
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(2500)
    return page.evaluate(
        """() => {
            const c = document.documentElement.outerHTML;
            const imgs = [...document.querySelectorAll('img')].filter(i =>
                (i.getAttribute('src') || '').includes('article-images.zsxq.com')
                && !!(i.offsetWidth || i.offsetHeight || i.getClientRects().length));
            return {placeholder: c.includes('disableDownload'), visible: imgs.length};
        }"""
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--issues", default=str(OUT / "batch50_1221_image_issues.json"))
    ap.add_argument("--pause", type=int, default=10, help="每篇修复间隔秒数（防图床限流）")
    ap.add_argument("--limit", type=int, default=0, help="本次最多修复篇数，0=全部")
    args = ap.parse_args()

    issues = load_json(args.issues)
    if not issues:
        print("未找到问题清单", flush=True)
        return 1
    bad = issues["image_failed"]
    ledger = load_json(OUT / "published.json", {})
    pending = load_json(OUT / "pending_657.json", [])
    cnb_by_aid = {x["aid"]: x["url"] for x in pending}
    for k, v in ledger.items():
        if isinstance(v, dict) and v.get("source"):
            cnb_by_aid.setdefault(k, v["source"])

    results = []
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(ROOT / "browser_data"), headless=False,
            locale="zh-CN", viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        # 先在线复核，跳过已自愈/已修复的文章
        todo = []
        for it in bad:
            try:
                st = check_online(page, it["url"])
            except Exception as exc:
                st = {"error": str(exc)[:120]}
            ok = (not st.get("placeholder")) and st.get("visible", 0) >= it["orig"]
            print(f"CHECK #{it['idx']} {it['aid']} orig={it['orig']} -> {st} {'OK' if ok else 'NEED_REPAIR'}", flush=True)
            results.append({"idx": it["idx"], "aid": it["aid"], "url": it["url"], "orig": it["orig"],
                            "pre": st, "status": "already_ok" if ok else "pending"})
            if not ok:
                todo.append(it)
        ctx.close()

    if args.limit > 0:
        todo = todo[:args.limit]

    print(f"待修复 {len(todo)} 篇", flush=True)
    for n, it in enumerate(todo, 1):
        src = cnb_by_aid.get(it["aid"])
        if not src:
            print(f"SKIP #{it['idx']} {it['aid']}: 找不到博客园原文 URL", flush=True)
            continue
        print(f"[{n}/{len(todo)}] REPAIR #{it['idx']} {it['aid']} <- {src}", flush=True)
        cmd = [PY, str(SYNC), src, "--update", it["url"], "--column", COLUMN, "--login-wait", "120"]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        status = "error"
        for line in out.split("\n"):
            if line.startswith("STATUS:"):
                status = line.split(":", 1)[1].strip().split()[0]
        print(f"  -> {status}", flush=True)
        if status != "published":
            print("  " + out.strip()[-600:].replace("\n", "\n  "), flush=True)
        rec = next((x for x in results if x["aid"] == it["aid"]), None)
        if rec:
            rec["repair_status"] = status
            rec["repair_log"] = out.strip()[-1500:]
        if n < len(todo) and args.pause > 0:
            print(f"  [限速] 暂停 {args.pause}s ...", flush=True)
            time.sleep(args.pause)

    report_path = OUT / "repair_result.json"
    save_json(report_path, results)
    print(f"REPORT: {report_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
