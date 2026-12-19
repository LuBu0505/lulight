"""博文分身 Agent 命令行入口。"""
from __future__ import annotations

import argparse
import importlib.util
import sys

from blogsync.config import ROOT

from . import orchestrator, pending as queue, scanner, stats
from .config import load_agent_config
from .preflight import run_preflight
from .registry import ORDER, PLATFORMS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="blogsync_agent", description="博文分身 Agent")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="扫描新文章并执行 8 平台同步")
    run.add_argument("--limit", type=int, help="本轮最多处理几篇新文章")
    run.add_argument("--mode", choices=["publish", "draft"], help="覆盖配置中的发布模式")
    run.add_argument("--platforms", help="逗号分隔，默认全部 8 个平台")
    run.add_argument("--no-comments", action="store_true", help="不分发评价评论")
    run.add_argument("--dry-run", action="store_true", help="只打印将执行的命令")
    run.add_argument("--config", help="配置文件路径")

    scan = sub.add_parser("scan", help="只扫描新文章，不发布")
    scan.add_argument("--limit", type=int)
    scan.add_argument("--config")

    pre = sub.add_parser("preflight", help="只检查 8 平台登录态")
    pre.add_argument("--platforms", help="逗号分隔")
    pre.add_argument("--config")

    st = sub.add_parser("stats", help="生成周期统计")
    st.add_argument("--period", choices=["week", "month"], default="week")
    st.add_argument("--config")

    sub.add_parser("pending", help="查看跨运行重试队列")
    sub.add_parser("doctor", help="检查运行环境")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.command == "doctor":
        return _doctor()

    agent_cfg, harness_cfg, _ = load_agent_config(getattr(args, "config", None))

    if args.command == "run":
        platforms = None
        if getattr(args, "platforms", None):
            platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
        return orchestrator.run(
            agent_cfg,
            harness_cfg,
            limit=getattr(args, "limit", None),
            mode=getattr(args, "mode", None),
            platforms=platforms,
            no_comments=getattr(args, "no_comments", False),
            dry_run=getattr(args, "dry_run", False),
        )

    if args.command == "scan":
        if getattr(args, "limit", None):
            agent_cfg["limit"] = args.limit
        articles = scanner.discover(agent_cfg, harness_cfg)
        if not articles:
            print("没有发现新文章。")
            return 0
        for item in articles:
            print(f"{item['post_id']}\t{item['title']}\t{item['url']}")
        return 0

    if args.command == "preflight":
        platforms = ORDER
        if getattr(args, "platforms", None):
            platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
        results = run_preflight(platforms, agent_cfg["run_path"] / "preflight-only")
        for key in platforms:
            print(f"{PLATFORMS[key]['label']}\t{'OK' if results[key]['ok'] else '需登录'}\t{results[key]['detail']}")
        return 0

    if args.command == "stats":
        out = stats.generate(agent_cfg, args.period)
        print(f"统计报告：{out}")
        return 0

    if args.command == "pending":
        data = queue.load_pending(agent_cfg["pending_path"])
        if not data:
            print("重试队列为空。")
            return 0
        for post_id, rec in data.items():
            title = str(rec.get("title") or post_id)
            print(f"{post_id}\t{title}\t{rec.get('url', '')}")
            for platform, entry in (rec.get("platforms") or {}).items():
                print(
                    f"  - {PLATFORMS.get(platform, {}).get('label', platform)}: "
                    f"{entry.get('status')} 尝试 {entry.get('attempts', 0)} 次 "
                    f"{entry.get('reason', '')[:100]}"
                )
        return 0
    return 2


def _doctor() -> int:
    print("== Python 依赖")
    for name in ("yaml", "bs4", "playwright"):
        ok = bool(importlib.util.find_spec(name))
        print(f"  {'OK ' if ok else 'FAIL'} {name}")
    print("== 发布脚本")
    for key, meta in PLATFORMS.items():
        path = ROOT / meta["script"]
        print(f"  {'OK ' if path.exists() else 'FAIL'} {key}: {path}")
    print("== 登录预检")
    path = ROOT / "tools" / "auth_check.py"
    print(f"  {'OK ' if path.exists() else 'FAIL'} {path}")
    print("== 主 profile")
    for name in ("browser_data", "browser_data_wechat", "browser_data_github"):
        path = ROOT / name
        print(f"  {'OK ' if path.is_dir() else 'WARN'} {path}")
    return 0
