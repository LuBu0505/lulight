"""博客同步 Harness 命令行入口。

示例：
    python -m blogsync probe <URL>
    python -m blogsync sync <URL> --dry-run
    python -m blogsync sync <URL> --platforms zhihu,51cto
    python -m blogsync status
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys

from .canonical import build_article, save_article
from .config import ROOT, load_config, resolve_path
from .llm import enhance
from .runner import run_sync
from .state import load_state


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="blogsync", description="博客园文章多平台同步 Harness")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="同步文章到选定平台")
    sync.add_argument("urls", nargs="+", help="博客园文章 URL（可多个，串行处理）")
    sync.add_argument("--platforms", help="逗号分隔，默认读 harness.platforms")
    sync.add_argument("--mode", choices=["draft", "publish"], help="覆盖配置中的发布模式")
    sync.add_argument("--dry-run", action="store_true", help="只生成命令与报告，不启动浏览器")
    sync.add_argument("--force", action="store_true", help="忽略状态账本，强制重发")
    sync.add_argument("--only-failed", action="store_true", help="只重试账本中未成功的平台")
    sync.add_argument("--no-llm", action="store_true", help="禁用大模型增强，强制规则版")
    sync.add_argument("--login-wait", type=int, help="等待人工登录秒数")
    sync.add_argument("--timeout", type=int, help="单平台超时秒数")
    sync.add_argument("--config", help="配置文件路径")

    probe = sub.add_parser("probe", help="只抓取与增强，验证内容，不启动浏览器")
    probe.add_argument("url", help="博客园文章 URL")
    probe.add_argument("--no-llm", action="store_true")
    probe.add_argument("--config", help="配置文件路径")

    status = sub.add_parser("status", help="查看状态账本")
    status.add_argument("--url", help="只看某篇文章")
    status.add_argument("--config", help="配置文件路径")

    sub.add_parser("doctor", help="检查运行前置条件")
    return parser


def _cmd_probe(args, cfg) -> int:
    article = build_article(args.url, resolve_path(cfg["article_dir"]))
    enhanced = enhance(article, cfg, enabled=not args.no_llm)
    save_article(article)
    stat = article["stats"]
    print(f"标题: {enhanced['title']}")
    print(f"原标: {article['title']}")
    print(f"摘要: {enhanced['abstract'][:120]}")
    print(f"统计: {stat}")
    print(f"增强: {enhanced['provider']}")
    if enhanced.get("notes"):
        print(f"提示: {enhanced['notes']}")
    print(f"文章 JSON: {article['path']}")
    return 0


def _cmd_status(args, cfg) -> int:
    ledger = load_state(resolve_path(cfg["state_file"]))
    records = ledger.get("records", {})
    if args.url:
        from .state import key_for

        records = {k: v for k, v in records.items() if k == key_for(args.url)}
    if not records:
        print("状态账本为空。")
        return 0
    print(f"{'文章':<44} {'平台':<10} {'状态':<22} {'地址'}")
    for rec in records.values():
        for platform, entry in rec.get("platforms", {}).items():
            title = str(rec.get("title", ""))[:40]
            print(f"{title:<44} {platform:<10} {entry.get('status',''):<22} {entry.get('url','')}")
    return 0


def _cmd_doctor() -> int:
    print("== 配置")
    try:
        cfg = load_config()
        print(f"  OK  config/config.yaml；平台={','.join(cfg['platforms'])} 模式={cfg['mode']}")
    except Exception as exc:
        print(f"  FAIL 配置错误: {exc}")
        return 1
    print("== Python 依赖")
    for name in ("yaml", "bs4", "requests", "playwright"):
        print(f"  {'OK ' if importlib.util.find_spec(name) else 'FAIL'} {name}")
    print("== 发布脚本")
    for platform, meta in [("zhihu", "zhihu_publish.py"), ("51cto", "cto51_sync.py"),
                           ("jianshu", "jianshu_sync.py"), ("aliyun", "aliyun_sync.py"),
                           ("xingqiu", "xingqiu_sync.py"), ("wechat", "wechat_sync.py")]:
        path = ROOT / "tools" / meta
        print(f"  {'OK ' if path.exists() else 'FAIL'} {platform}: {path}")
    profile = ROOT / "browser_data"
    print(f"  {'OK ' if profile.is_dir() else 'WARN'} 浏览器 profile: {profile}")
    key_env = cfg["llm"].get("api_key_env", "OPENAI_API_KEY")
    print(f"  {'OK ' if os.environ.get(key_env) else 'INFO'} LLM Key 环境变量 {key_env}: "
          f"{'已设置' if os.environ.get(key_env) else '未设置（可用规则版）'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "doctor":
        return _cmd_doctor()
    try:
        cfg = load_config(getattr(args, "config", None))
    except Exception as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    if args.command == "probe":
        return _cmd_probe(args, cfg)
    if args.command == "status":
        return _cmd_status(args, cfg)
    if args.platforms:
        args.platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
    else:
        args.platforms = None
    return run_sync(args.urls, cfg, args)
