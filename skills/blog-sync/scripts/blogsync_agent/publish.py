"""并行发布执行器：每个平台一个子进程 + 独立 profile，互不阻塞。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from blogsync.config import ROOT

from .registry import AMBIGUOUS, FAILED, PARKED, PLATFORMS, RETRYABLE, SUCCESS, report_path


def build_command(platform: str, article: dict, agent_cfg: dict) -> list[str]:
    meta = PLATFORMS[platform]
    enhanced = article.get("enhanced") or {}
    title = str(enhanced.get("title") or article.get("title") or "").strip()
    abstract = str(enhanced.get("abstract") or "").strip()
    cmd = [sys.executable, str(ROOT / meta["script"]), article["source"]]
    if title:
        cmd += ["--title", title]
    if platform == "aliyun" and abstract:
        cmd += ["--abstract", abstract]
    if platform == "csdn" and abstract:
        cmd += ["--summary", abstract]

    mode = agent_cfg.get("mode", "publish")
    if mode == "draft":
        if platform in ("cto51", "zhihu", "aliyun", "csdn"):
            cmd.append("--draft")
        else:
            cmd.append("--fill-only")

    # 简书发新文必须 --new，否则会覆盖旧笔记；fill-only 也保留以防 writer 指向旧笔记
    if platform == "jianshu":
        cmd.append("--new")
    if meta.get("login_wait"):
        # 认证不通过的平台可用环境变量 BLOGSYNC_LOGIN_WAIT 覆盖等待时长（如人工登录 10 分钟）
        wait = os.environ.get("BLOGSYNC_LOGIN_WAIT") or agent_cfg.get("login_wait", 900)
        cmd += ["--login-wait", str(int(wait))]
    return cmd


def _parse_md(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    status = re.search(r"^-\s*状态：(.+)$", text, re.M)
    url = re.search(r"^-\s*(?:知乎地址|文章地址|地址)：(.+)$", text, re.M)
    link = url.group(1).strip() if url else ""
    if link == "（无）":
        link = ""
    raw_status = status.group(1).strip() if status else "unknown"
    # 报告常在状态后追加人工复核说明，只取首个状态词
    clean_status = re.split(r"[\s（(，,]", raw_status, maxsplit=1)[0] or "unknown"
    return {"status": clean_status, "url": link if link.startswith("http") else ""}


def _parse_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    status = str(data.get("status") or "unknown")
    link = str(
        data.get("article_link")
        or data.get("public_url")
        or data.get("url")
        or data.get("final_url")
        or data.get("page_url")
        or ""
    )
    for container in ("after", "publish_action", "post_publish"):
        value = data.get(container)
        if not link and isinstance(value, dict):
            link = str(value.get("url") or "")
    return {"status": status, "url": link if link.startswith("http") else ""}


def parse_report(path: Path, platform: str) -> dict:
    """供幂等预检与异步复核共用的报告解析入口。"""
    if PLATFORMS[platform]["report_kind"] == "md":
        return _parse_md(path)
    return _parse_json(path)


def normalize_status(status: str, exit_code: int, has_report: bool) -> str:
    """进程退出码不能证明发布成功；模糊状态一律冻结，不进入自动重试。"""
    status = str(status or "unknown")
    if status in SUCCESS or status in AMBIGUOUS or status in PARKED or status in RETRYABLE:
        return status
    if not has_report and exit_code == 0:
        return "submitted_unverified"
    if exit_code != 0:
        return "failed"
    return "submitted_unverified"


def run_one(
    platform: str,
    article: dict,
    agent_cfg: dict,
    env: dict,
    run_dir: Path,
) -> dict:
    cmd = build_command(platform, article, agent_cfg)
    log_path = run_dir / f"{platform}.log"
    title = (article.get("enhanced") or {}).get("title", article.get("title", ""))
    base = {
        "source": article["source"],
        "post_id": article["post_id"],
        "title": title,
        "platform": platform,
        "status": "failed",
        "url": "",
        "error": "",
        "log": str(log_path),
        "report": "",
        "command": " ".join(cmd),
        "exit_code": -1,
    }
    try:
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            proc = subprocess.run(
                cmd,
                cwd=str(ROOT),
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=int(agent_cfg.get("timeout", 1800)),
                check=False,
            )
        base["exit_code"] = proc.returncode
    except subprocess.TimeoutExpired:
        base["status"] = "timeout"
        base["error"] = f"超过 {agent_cfg.get('timeout', 1800)} 秒"
        return base
    except OSError as exc:
        base["error"] = str(exc)
        return base

    rp = report_path(platform, article["post_id"])
    has_report = rp.exists()
    if has_report:
        base["report"] = str(rp)
        try:
            parsed = parse_report(rp, platform)
            base["status"] = parsed["status"]
            base["url"] = parsed["url"]
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            base["error"] = f"报告解析失败: {exc}"
            base["status"] = "submitted_unverified"
    else:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:] if log_path.exists() else ""
        base["error"] = f"未找到发布报告；日志尾部: {tail[-300:]}"

    base["status"] = normalize_status(base["status"], base["exit_code"], has_report)
    if base["status"] in SUCCESS:
        base["error"] = ""
    elif base["status"] in AMBIGUOUS:
        base["error"] = (base["error"] + "；状态模糊，冻结不自动重发").strip("；")
    return base


def publish_all(
    platforms: list[str],
    article: dict,
    agent_cfg: dict,
    envs: dict[str, dict],
    run_dir: Path,
) -> list[dict]:
    results: list[dict] = []
    workers = max(1, min(int(agent_cfg.get("parallel", 8)), max(1, len(platforms))))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(run_one, p, article, agent_cfg, envs[p], run_dir): p
            for p in platforms
        }
        for future in as_completed(futures):
            platform = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({
                    "source": article["source"],
                    "post_id": article["post_id"],
                    "title": (article.get("enhanced") or {}).get("title", article.get("title", "")),
                    "platform": platform,
                    "status": "failed",
                    "url": "",
                    "error": f"执行器异常: {type(exc).__name__}: {exc}",
                    "log": "",
                    "report": "",
                    "command": "",
                    "exit_code": -1,
                })
    order = {p: i for i, p in enumerate(platforms)}
    results.sort(key=lambda r: order.get(r["platform"], 999))
    return results
