"""跨运行重试队列：失败平台留到下一轮，成功平台永不重发。"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from blogsync.fsutil import native_mkdir, native_write

from .registry import AMBIGUOUS, PARKED, RETRYABLE, SUCCESS


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_pending(path: Path) -> dict:
    return _load(path)


def _save(path: Path, data: dict) -> None:
    native_mkdir(path.parent, parents=True)
    native_write(path, json.dumps(data, ensure_ascii=False, indent=2))


def due(agent_cfg: dict) -> list[dict]:
    """返回到期可重试的文章；模糊/人工挂起的条目不动。"""
    data = _load(agent_cfg["pending_path"])
    now = time.time()
    out = []
    for post_id, rec in data.items():
        platforms = rec.get("platforms") or {}
        if not any(
            ((entry or {}).get("status") in RETRYABLE
             or (entry or {}).get("status") == "retry_waiting")
            and float((entry or {}).get("next_at", 0)) <= now
            for entry in platforms.values()
        ):
            continue
        out.append({
            "post_id": post_id,
            "url": str(rec.get("url") or ""),
            "title": str(rec.get("title") or post_id),
            "source_page": -1,
            "from_pending": True,
        })
    return out


def update(
    agent_cfg: dict,
    article: dict,
    results: list[dict],
    selected: list[str],
) -> dict:
    """按平台结果更新队列，返回本轮写入的队列条目。"""
    retry_cfg = agent_cfg.get("retry") or {}
    max_attempts = max(1, int(retry_cfg.get("max_attempts", 2)))
    base_delay = max(1, int(retry_cfg.get("base_delay", 60)))
    max_delay = max(base_delay, int(retry_cfg.get("max_delay", 900)))
    data = _load(agent_cfg["pending_path"])
    post_id = str(article.get("post_id") or "")
    rec = data.get(post_id) or {
        "url": article.get("source", ""),
        "title": article.get("title", ""),
        "platforms": {},
    }
    rec["url"] = article.get("source", rec.get("url", ""))
    rec["title"] = article.get("title", rec.get("title", ""))
    rec["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    platforms = rec.setdefault("platforms", {})
    for platform in selected:
        result = next((r for r in results if r.get("platform") == platform), None)
        if result is None:
            continue
        status = str(result.get("status") or "failed")
        previous = platforms.get(platform) or {}
        attempts = int(previous.get("attempts", 0)) + 1

        if status in SUCCESS or status == "skipped_idempotent":
            platforms.pop(platform, None)
            continue

        # 登录失效也要留到下一轮：文章已标记 seen，若不入队就永远不会补发。
        if status in {"need_login", "login_timeout"}:
            delay = min(max_delay, base_delay * (2 ** max(0, attempts - 1)))
            platforms[platform] = {
                "status": "retry_waiting",
                "reason": str(result.get("error") or status)[:300],
                "attempts": attempts,
                "next_at": time.time() + delay,
                "url": "",
                "updated": rec["updated"],
            }
            continue

        if status in AMBIGUOUS or status in PARKED:
            platforms[platform] = {
                "status": "parked" if status in AMBIGUOUS else status,
                "reason": str(result.get("error") or status)[:300],
                "attempts": attempts,
                "next_at": 0,
                "url": str(result.get("url") or ""),
                "updated": rec["updated"],
            }
            continue

        if status in RETRYABLE:
            if attempts >= max_attempts:
                platforms[platform] = {
                    "status": "retry_exhausted",
                    "reason": str(result.get("error") or status)[:300],
                    "attempts": attempts,
                    "next_at": 0,
                    "url": "",
                    "updated": rec["updated"],
                }
            else:
                delay = min(max_delay, base_delay * (2 ** (attempts - 1)))
                platforms[platform] = {
                    "status": "retry_waiting",
                    "reason": str(result.get("error") or status)[:300],
                    "attempts": attempts,
                    "next_at": time.time() + delay,
                    "url": "",
                    "updated": rec["updated"],
                }
            continue

        platforms[platform] = {
            "status": status,
            "reason": str(result.get("error") or "")[:300],
            "attempts": attempts,
            "next_at": 0,
            "url": str(result.get("url") or ""),
            "updated": rec["updated"],
        }

    if platforms:
        data[post_id] = rec
    else:
        data.pop(post_id, None)
    _save(agent_cfg["pending_path"], data)
    return rec
