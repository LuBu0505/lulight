"""Harness 输入桥：发布脚本通过环境变量复用 canonical 原文。

未设置环境变量或 URL 不匹配时返回 None，脚本行为与独立运行时完全一致。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ENV = "BLOGSYNC_ARTICLE_JSON"


def canonical_for(url: str) -> dict | None:
    path = os.environ.get(ENV, "").strip()
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if data.get("source") != url or not data.get("body_html"):
        return None
    return data
