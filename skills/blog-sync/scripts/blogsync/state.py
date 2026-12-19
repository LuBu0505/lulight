"""幂等状态账本：source + platform → 发布状态 / 目标地址 / 尝试次数。

写入采用临时文件 + os.replace 原子替换，避免并发中断留下半截 JSON。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

SUCCESS = {"published", "draft", "fill_only", "submitted_unverified"}


def key_for(url: str) -> str:
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:16]


def empty_state() -> dict:
    return {"version": 1, "updated": "", "records": {}}


def load_state(path: Path) -> dict:
    if not path.exists():
        return empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("records"), dict):
            return empty_state()
        return data
    except (json.JSONDecodeError, OSError):
        return empty_state()


def save_state(path: Path, state: dict) -> None:
    from .fsutil import native_mkdir, native_write

    native_mkdir(path.parent, parents=True)
    state["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    tmp = path.with_suffix(path.suffix + ".tmp")
    native_write(tmp, payload)
    os.replace(tmp, path)


def record_for(state: dict, url: str) -> dict:
    key = key_for(url)
    rec = state["records"].setdefault(key, {"source": url, "platforms": {}})
    rec.setdefault("source", url)
    rec.setdefault("platforms", {})
    return rec


def update_result(state: dict, url: str, platform: str, result: dict, mode: str) -> None:
    rec = record_for(state, url)
    prev = rec["platforms"].get(platform, {})
    rec["platforms"][platform] = {
        "status": result.get("status", "unknown"),
        "url": result.get("url", ""),
        "mode": mode,
        "attempts": int(prev.get("attempts", 0)) + 1,
        "last_run": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "error": str(result.get("error") or "")[:500],
        "report": result.get("report", ""),
    }
    rec["title"] = result.get("title") or rec.get("title", "")


def should_skip(state: dict, url: str, platform: str, force: bool, only_failed: bool) -> bool:
    if force:
        return False
    entry = state["records"].get(key_for(url), {}).get("platforms", {}).get(platform)
    if not entry:
        return False
    if entry.get("status") in SUCCESS:
        return True
    if only_failed:
        return False
    return False
