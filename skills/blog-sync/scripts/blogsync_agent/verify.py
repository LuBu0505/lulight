"""异步复核：进程退出后再查平台账本/报告，确认是否迟到的成功。"""
from __future__ import annotations

import time

from . import idempotency
from .registry import AMBIGUOUS, SUCCESS


def verify(platform: str, article: dict, agent_cfg: dict, status: str = "") -> dict:
    retry_cfg = agent_cfg.get("retry") or {}
    attempts = max(1, int(retry_cfg.get("verify_attempts", 2)))
    interval = max(0, int(retry_cfg.get("verify_interval", 30)))
    info = idempotency.check_published(platform, article, agent_cfg)

    for attempt in range(attempts):
        if info["published"]:
            return {
                "verified": True,
                "status": "published",
                "url": info["url"],
                "reason": info["reason"],
                "attempts": attempt + 1,
            }
        if attempt + 1 < attempts:
            time.sleep(interval)
            info = idempotency.check_published(platform, article, agent_cfg)

    if info["ambiguous"]:
        return {
            "verified": False,
            "status": "submitted_unverified",
            "url": info["url"],
            "reason": "仍未取得可验证的成功证据，冻结",
            "attempts": attempts,
        }
    return {
        "verified": False,
        "status": status or "failed",
        "url": "",
        "reason": "复核未发现发布记录",
        "attempts": attempts,
    }
