"""五平台 adapter：把现有发布脚本包装成统一命令 + 统一结果解析。

不重新实现发布逻辑，只负责：构造命令行、执行、读取脚本自己的报告、归一化状态。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .config import ROOT

PLATFORMS: dict = {
    "zhihu": {
        "label": "知乎",
        "script": "zhihu_publish.py",
        "report_kind": "md",
    },
    "51cto": {
        "label": "51CTO",
        "script": "cto51_sync.py",
        "report_kind": "json",
    },
    "jianshu": {
        "label": "简书",
        "script": "jianshu_sync.py",
        "report_kind": "json",
    },
    "aliyun": {
        "label": "阿里云",
        "script": "aliyun_sync.py",
        "report_kind": "json",
    },
    "xingqiu": {
        "label": "知识星球",
        "script": "xingqiu_sync.py",
        "report_kind": "json",
    },
    "wechat": {
        "label": "微信公众号",
        "script": "wechat_sync.py",
        "report_kind": "json",
    },
}


def report_path(platform: str, post_id: str) -> Path:
    if platform == "zhihu":
        return ROOT / "outputs" / "zhihu_publish" / f"{post_id}-report.md"
    folder = "51cto" if platform == "51cto" else platform
    return ROOT / "outputs" / folder / post_id / "report.json"


def build_command(platform: str, article: dict, mode: str, login_wait: int) -> list[str]:
    enhanced = article.get("enhanced") or {}
    cmd = [sys.executable, str(ROOT / "tools" / PLATFORMS[platform]["script"]), article["source"]]
    title = str(enhanced.get("title") or "").strip()
    if title:
        cmd += ["--title", title]
    if platform == "aliyun":
        abstract = str(enhanced.get("abstract") or "").strip()
        if abstract:
            cmd += ["--abstract", abstract]
    if platform == "51cto":
        if mode == "draft":
            cmd += ["--draft"]
        cmd += ["--login-wait", str(login_wait)]
    elif platform == "zhihu":
        if mode == "draft":
            cmd += ["--draft"]
    elif platform == "jianshu":
        # 简书没有原生草稿接口；草稿模式下只填写并截图，不点发布
        if mode == "draft":
            cmd += ["--fill-only"]
        cmd += ["--login-wait", str(login_wait)]
    elif platform == "aliyun":
        if mode == "draft":
            cmd += ["--draft"]
        cmd += ["--login-wait", str(login_wait)]
    elif platform == "xingqiu":
        # 知识星球无原生草稿接口；草稿模式下只填写并截图，不点发布
        if mode == "draft":
            cmd += ["--fill-only"]
        cmd += ["--login-wait", str(login_wait)]
    elif platform == "wechat":
        # 微信公众号无原生草稿接口；draft 映射为 --fill-only（只填写不发表）
        if mode == "draft":
            cmd += ["--fill-only"]
        cmd += ["--login-wait", str(login_wait)]
    return cmd


def _parse_md(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    status = re.search(r"^-\s*状态：(.+)$", text, re.M)
    url = re.search(r"^-\s*知乎地址：(.+)$", text, re.M)
    value = (status.group(1).strip() if status else "unknown")
    link = (url.group(1).strip() if url else "")
    if link == "（无）":
        link = ""
    return {"status": value, "url": link if link.startswith("http") else ""}


def _parse_json(path: Path, platform: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    status = str(data.get("status") or "unknown")
    link = str(
        data.get("article_link")
        or data.get("public_url")
        or data.get("url")
        or data.get("final_url")
        or ""
    )
    if not link and isinstance(data.get("after"), dict):
        link = str(data["after"].get("url") or "")
    if not link and isinstance(data.get("publish_action"), dict):
        link = str(data["publish_action"].get("url") or "")
    if platform == "51cto" and not link and status == "published":
        link = str(data.get("post_publish", {}).get("url") or "")
    return {"status": status, "url": link if link.startswith("http") else ""}


def _from_exit_code(code: int, tail: str) -> dict:
    return {
        "status": "unknown" if code == 0 else "failed",
        "url": "",
        "error": "" if code == 0 else tail[-500:],
    }


def execute(
    platform: str,
    article: dict,
    mode: str,
    login_wait: int,
    timeout: int,
    run_dir: Path,
    canonical_env: str,
) -> dict:
    from .fsutil import native_write

    cmd = build_command(platform, article, mode, login_wait)
    native_write(run_dir / f"{platform}-cmd.txt", " ".join(cmd))
    log_path = run_dir / f"{platform}.log"
    env = os.environ.copy()
    env[canonical_env] = article["path"]
    env["PYTHONIOENCODING"] = "utf-8"

    print(f"  $ {' '.join(cmd[:6])} ...", flush=True)
    try:
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            proc = subprocess.run(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                cwd=str(ROOT),
                env=env,
                check=False,
            )
        code = proc.returncode
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "url": "",
            "error": f"超过 {timeout} 秒，已终止",
            "log": str(log_path),
            "command": " ".join(cmd),
        }
    except OSError as exc:
        return {"status": "failed", "url": "", "error": str(exc), "log": "", "command": " ".join(cmd)}

    tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:] if log_path.exists() else ""
    parsed = _from_exit_code(code, tail)
    rp = report_path(platform, article["post_id"])
    if rp.exists():
        try:
            parsed = _parse_md(rp) if PLATFORMS[platform]["report_kind"] == "md" else _parse_json(rp, platform)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            parsed["error"] = f"报告解析失败: {exc}"
    elif code != 0:
        parsed["status"] = "failed"

    parsed["exit_code"] = code
    parsed["log"] = str(log_path)
    parsed["report"] = str(rp) if rp.exists() else ""
    parsed["command"] = " ".join(cmd)
    parsed["title"] = (article.get("enhanced") or {}).get("title", article.get("title", ""))
    return parsed
