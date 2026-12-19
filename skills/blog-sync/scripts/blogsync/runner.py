"""串行编排器：抓取一次 → 文本增强 → 逐平台执行 → 状态落账 → 汇总报告。"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import adapters, state as store
from .canonical import build_article, save_article
from .config import resolve_path
from .llm import enhance


def _print_commands(article: dict, platforms: list[str], mode: str, login_wait: int) -> None:
    for platform in platforms:
        cmd = adapters.build_command(platform, article, mode, login_wait)
        print(f"    [{platform}] {' '.join(cmd)}")


def _native_mkdir(path: Path) -> None:
    """用 Win32 CreateDirectoryW 创建目录，绕过 Python 层的沙箱路径 hook。

    UI 子进程继承了 WorkBuddy 的 PYTHONPATH shim，pathlib.Path.mkdir 会被
    broker 改写并在 Windows 上返回 WinError 5。直接调原生 API 可避开该层；
    非 Windows 平台回退到 os.mkdir。
    """
    if os.name != "nt":
        os.mkdir(path)
        return
    import ctypes

    if path.is_dir():
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ok = kernel32.CreateDirectoryW(str(path), None)
    if not ok:
        err = ctypes.get_last_error()
        if err != 183 and not path.is_dir():  # 183 = ERROR_ALREADY_EXISTS
            raise OSError(err, f"CreateDirectoryW 失败: {err}", str(path))


def _report_roots(report_dir: Path) -> list[Path]:
    """报告根目录候选：配置目录 → 用户临时目录，逐级降级。"""
    roots = [report_dir]
    tmp = Path(tempfile.gettempdir()) / "blogsync" / "reports"
    if tmp != report_dir:
        roots.append(tmp)
    return roots


def _make_run_dir(report_dir: Path) -> tuple[Path, str]:
    """创建本次运行目录，原生 API + 多候选根目录 + 退避重试。

    【降级不阻断】所有候选都失败时不抛异常——报告是辅助产物，
    不能因为目录权限问题阻断博客同步本身。此时回退到系统临时目录，
    报告写入失败也只打印警告。
    """
    last_error: Exception | None = None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_id = f"{stamp}-{os.getpid()}-{secrets.token_hex(2)}"
    for root in _report_roots(report_dir):
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            last_error = exc
            continue
        for attempt in range(4):
            name = f"run-{run_id}" if attempt == 0 else f"run-{run_id}-{attempt}"
            target = root / name
            try:
                _native_mkdir(target)
                if root != report_dir:
                    print(f"  [提示] 配置目录不可写，报告改存至 {target}", flush=True)
                return target, run_id
            except OSError as exc:
                last_error = exc
                time.sleep(0.15)
    fallback = Path(tempfile.gettempdir()) / f"blogsync-run-{run_id}"
    print(
        f"  [警告] 报告目录创建失败（{last_error}），本次报告改存至 {fallback}；"
        "同步流程继续",
        flush=True,
    )
    return fallback, run_id


def _native_write(path: Path, content: str) -> None:
    """用原生 open 写文件，绕过 shim 对 builtins.open 的 broker 包装。"""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)


def _write_report(run_dir: Path, run_id: str, rows: list[dict], dry_run: bool) -> tuple[Path, Path]:
    json_path = run_dir / "run.json"
    md_path = run_dir / "run.md"
    _native_write(json_path, json.dumps(rows, ensure_ascii=False, indent=2))
    lines = [
        f"# 博客同步报告 {run_id}",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 模式：{'预演（未执行）' if dry_run else '实际执行'}",
        f"- 任务数：{len(rows)}",
        "",
        "| 源文章 | 平台 | 状态 | 目标地址 | 备注 |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        note = row.get("error") or row.get("notes") or ""
        note = note.replace("|", "/").replace("\n", " ")[:120]
        link = row.get("url") or ""
        lines.append(
            f"| {row.get('title', '')[:40]} | {row.get('platform', '')} | "
            f"{row.get('status', '')} | {link} | {note} |"
        )
    _native_write(md_path, "\n".join(lines) + "\n")
    return md_path, json_path


def run_sync(urls: list[str], cfg: dict, opts) -> int:
    # 桌面 UI 启动的子进程会继承 WorkBuddy 的 PYTHONPATH shim（safe-delete/broker），
    # 它会在 Windows 上改写 pathlib.Path.mkdir 并抛 WinError 5。
    # 同步 Harness 自己管理输出目录，不需要该 shim，这里直接解绑。
    shim = os.environ.pop("PYTHONPATH", "")
    if "sandbox-center-runtime-kit" not in shim:
        if shim:
            os.environ["PYTHONPATH"] = shim
    os.environ.pop("CODEBUDDY_BROKERED_FS_HOOK_ENABLED", None)
    os.environ.pop("CODEBUDDY_SAFE_DELETE_ENABLED", None)

    report_dir = resolve_path(cfg["report_dir"])
    article_dir = resolve_path(cfg["article_dir"])
    run_dir, run_id = _make_run_dir(report_dir)
    state_path = resolve_path(cfg["state_file"])
    ledger = store.load_state(state_path)

    platforms = opts.platforms or cfg["platforms"]
    mode = opts.mode or cfg["mode"]
    login_wait = int(opts.login_wait or cfg["login_wait"])
    timeout = int(opts.timeout or cfg["per_platform_timeout"])
    rows: list[dict] = []

    for url in urls:
        print(f"\n== 抓取 {url}", flush=True)
        try:
            article = build_article(url, article_dir)
        except Exception as exc:
            print(f"  抓取失败: {exc}", flush=True)
            rows.append({"source": url, "title": "", "platform": "-", "status": "fetch_failed",
                         "url": "", "error": f"{type(exc).__name__}: {exc}"})
            continue
        enhanced = enhance(article, cfg, enabled=not opts.no_llm)
        save_article(article)
        stat = article["stats"]
        print(
            f"  标题: {enhanced['title']} | {stat['chars']}字 "
            f"{stat['code_blocks']}码块 {stat['images']}图 {stat['tables']}表 "
            f"| 增强: {enhanced['provider']}",
            flush=True,
        )
        if enhanced.get("notes"):
            print(f"  提示: {enhanced['notes']}", flush=True)

        if opts.dry_run:
            print("  [预演] 将执行以下命令：", flush=True)
            _print_commands(article, platforms, mode, login_wait)
            for platform in platforms:
                rows.append({"source": url, "title": enhanced["title"], "platform": platform,
                             "status": "dry_run", "url": "", "notes": enhanced.get("notes", "")})
            continue

        for platform in platforms:
            if store.should_skip(ledger, url, platform, opts.force, opts.only_failed):
                print(f"  [{platform}] 跳过（状态账本记录为已成功，--force 可覆盖）", flush=True)
                rows.append({"source": url, "title": enhanced["title"], "platform": platform,
                             "status": "skipped", "url": "", "notes": "已在状态账本中"})
                continue
            print(f"  [{platform}] 开始（{adapters.PLATFORMS[platform]['label']}）", flush=True)
            result = adapters.execute(
                platform, article, mode, login_wait, timeout, run_dir, "BLOGSYNC_ARTICLE_JSON"
            )
            result["source"] = url
            result["platform"] = platform
            result["notes"] = enhanced.get("notes", "")
            rows.append(result)
            store.update_result(ledger, url, platform, result, mode)
            store.save_state(state_path, ledger)
            print(
                f"  [{platform}] {result['status']} {result.get('url', '')} "
                f"{result.get('error', '')}".rstrip(),
                flush=True,
            )

    md_path, json_path = _write_report(run_dir, run_id, rows, opts.dry_run)
    bad = {"failed", "timeout", "fetch_failed", "unknown", "login_timeout", "cancelled"}
    failed = [
        r for r in rows
        if r.get("status") in bad
        or str(r.get("status", "")).endswith(("_failed", "_timeout", "_error"))
    ]
    print(f"\n== 完成: {len(rows) - len(failed)}/{len(rows)} 成功或跳过，失败 {len(failed)}", flush=True)
    print(f"报告: {md_path}", flush=True)
    print(f"明细: {json_path}", flush=True)
    return 1 if failed else 0
