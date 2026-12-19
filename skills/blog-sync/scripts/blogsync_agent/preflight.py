"""调用现有 auth_check.py 做 8 平台登录预检，不等待人工，失效平台立即标记。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from blogsync.config import ROOT

from .registry import PLATFORMS


def run_preflight(platforms: list[str], run_dir: Path, timeout: int = 240) -> dict:
    """返回 {platform: {"ok": bool, "detail": str}}。"""
    out = run_dir / "preflight"
    native_out = out
    native_out.mkdir(parents=True, exist_ok=True)
    script = ROOT / "tools" / "auth_check.py"
    cmd = [
        sys.executable,
        str(script),
        "--wait-login",
        "0",
        "--only",
        ",".join(platforms),
        "--out",
        str(out),
    ]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    result = {p: {"ok": False, "detail": "未执行预检"} for p in platforms}
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        (out / "auth.log").write_text(proc.stdout or "", encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        tail = (exc.stdout or b"")[-2000:]
        if isinstance(tail, bytes):
            tail = tail.decode("utf-8", "replace")
        (out / "auth.log").write_text(tail, encoding="utf-8")
        for p in platforms:
            result[p] = {"ok": False, "detail": f"预检超时 {timeout}s"}
        return result
    except OSError as exc:
        for p in platforms:
            result[p] = {"ok": False, "detail": f"预检无法启动: {exc}"}
        return result

    report_path = out / "report.json"
    if not report_path.exists():
        detail = "预检未生成报告"
        if proc.returncode != 0:
            detail += f"，退出码 {proc.returncode}"
        for p in platforms:
            result[p] = {"ok": False, "detail": detail}
        return result

    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        for p in platforms:
            result[p] = {"ok": False, "detail": f"预检报告解析失败: {exc}"}
        return result

    for row in data.get("platforms", []):
        key = str(row.get("key") or "")
        if key not in result:
            continue
        ok = bool(row.get("logged_in"))
        detail = "" if ok else str(row.get("error") or row.get("url") or "需要人工登录")
        result[key] = {"ok": ok, "detail": detail[:300]}

    for p in platforms:
        if result[p]["detail"] == "未执行预检":
            result[p] = {"ok": False, "detail": "预检报告缺少该平台"}
    return result
