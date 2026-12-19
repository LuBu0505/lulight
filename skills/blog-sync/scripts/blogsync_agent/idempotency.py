"""幂等与并发安全：全局运行锁、SHA1 幂等键、发布前重复发布预检。

核心原则：宁可漏发，不可重发。任何无法证明未发布的平台都不自动重试。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path

from blogsync.config import ROOT
from blogsync.fsutil import native_mkdir
from blogsync.state import key_for, load_state

from .registry import AMBIGUOUS, PLATFORMS, SUCCESS, report_path


def idem_key(url: str, platform: str) -> str:
    raw = f"{url.strip()}|{platform}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:20]


def _platform_ledger_path(platform: str) -> Path:
    folder = "51cto" if platform == "cto51" else platform
    return ROOT / "outputs" / folder / "published.json"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _ledger_lookup(platform: str, article: dict) -> tuple[bool, str]:
    data = _read_json(_platform_ledger_path(platform))
    if not data:
        return False, ""
    url = str(article.get("source") or "")
    candidates = {
        str(article.get("post_id") or ""),
        url,
        url.split("?")[0],
        idem_key(url, platform),
    }
    candidates.discard("")
    for key, entry in data.items():
        if key not in candidates or not isinstance(entry, dict):
            continue
        target = str(entry.get("url") or "")
        return True, target if target.startswith("http") else "platform_ledger"
    return False, ""


def _report_lookup(platform: str, article: dict, state_path: Path) -> tuple[bool, str, bool]:
    """返回 (已发布, 地址, 模糊)。"""
    rp = report_path(platform, str(article.get("post_id") or ""))
    if rp.exists():
        from .publish import parse_report

        try:
            parsed = parse_report(rp, platform)
        except (OSError, ValueError, json.JSONDecodeError):
            return False, "", True
        status = str(parsed.get("status") or "")
        url = str(parsed.get("url") or "")
        if status in SUCCESS and url:
            return True, url, False
        if status in AMBIGUOUS or (url and status not in SUCCESS):
            return False, url, True

    ledger = load_state(state_path)
    entry = (
        ledger.get("records", {})
        .get(key_for(str(article.get("source") or "")), {})
        .get("platforms", {})
        .get(platform, {})
    )
    status = str(entry.get("status") or "")
    url = str(entry.get("url") or "")
    if status in SUCCESS and url:
        return True, url, False
    if status in AMBIGUOUS or (url and status not in SUCCESS):
        return False, url, True
    return False, "", False


def check_published(platform: str, article: dict, agent_cfg: dict) -> dict:
    """发布前预检。published=True 表示必须跳过；ambiguous=True 表示冻结不重试。"""
    state_path = agent_cfg["_state_path"]
    harness = load_state(state_path)
    entry = (
        harness.get("records", {})
        .get(key_for(str(article.get("source") or "")), {})
        .get("platforms", {})
        .get(platform, {})
    )
    status = str(entry.get("status") or "")
    url = str(entry.get("url") or "")
    if status in SUCCESS and url:
        return {"published": True, "ambiguous": False, "url": url, "reason": "harness_ledger"}
    if status in AMBIGUOUS:
        return {"published": False, "ambiguous": True, "url": url, "reason": "harness_ambiguous"}

    found, ledger_url = _ledger_lookup(platform, article)
    if found:
        return {"published": True, "ambiguous": False, "url": ledger_url, "reason": "platform_ledger"}

    found, report_url, ambiguous = _report_lookup(platform, article, state_path)
    if found:
        return {"published": True, "ambiguous": False, "url": report_url, "reason": "platform_report"}
    if ambiguous:
        return {"published": False, "ambiguous": True, "url": report_url, "reason": "report_ambiguous"}
    return {"published": False, "ambiguous": False, "url": "", "reason": ""}


def acquire_lock(agent_cfg: dict) -> Path | None:
    """用原子 O_EXCL 抢全局锁，避免两轮任务同时发布同一篇文章。"""
    path = agent_cfg["run_path"].parent / ".agent.lock"
    native_mkdir(path.parent, parents=True)
    ttl = int(agent_cfg.get("retry", {}).get("lock_ttl", 3600))
    for _ in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            payload = json.dumps({
                "pid": os.getpid(),
                "acquired_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False)
            os.write(fd, payload.encode("utf-8"))
            os.close(fd)
            return path
        except FileExistsError:
            try:
                stale = time.time() - path.stat().st_mtime > ttl
            except OSError:
                stale = False
            if not stale:
                return None
            try:
                suffix = f"{int(time.time())}-{secrets.token_hex(2)}"
                os.rename(path, path.with_name(f".agent.lock.stale-{suffix}"))
            except OSError:
                return None
    return None


def release_lock(path: Path | None) -> None:
    """safe-delete 环境下用 rename 归档，而不是删除锁文件。"""
    if path is None or not path.exists():
        return
    try:
        suffix = f"{int(time.time())}-{secrets.token_hex(2)}"
        os.rename(path, path.with_name(f".agent.lock.released-{suffix}"))
    except OSError:
        pass
