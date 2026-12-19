"""Harness 配置加载：只读取 config/config.yaml 的 harness 段，缺省值内建。

设计原则：原有 config.yaml 保持兼容；harness 段缺失时用内建默认值，
因此本模块可以在不修改旧配置的情况下工作。
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "platforms": ["zhihu", "51cto", "jianshu", "aliyun", "xingqiu", "wechat"],
    "state_file": "outputs/harness/state.json",
    "report_dir": "outputs/harness/reports",
    "article_dir": "outputs/harness/articles",
    "mode": "draft",
    "per_platform_timeout": 1800,
    "login_wait": 900,
    "retry": 0,
    "llm": {
        "enabled": False,
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
        "timeout": 30,
        "title_max_len": 100,
        "abstract_max_len": 200,
    },
}

VALID_PLATFORMS = {"zhihu", "51cto", "jianshu", "aliyun", "xingqiu", "wechat"}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def load_config(path: str | Path | None = None) -> dict:
    config_path = Path(path) if path else ROOT / "config" / "config.yaml"
    raw: dict = {}
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw = loaded
    harness = _deep_merge(DEFAULTS, raw.get("harness") or {})
    platforms = [str(p).lower() for p in harness.get("platforms") or []]
    unknown = [p for p in platforms if p not in VALID_PLATFORMS]
    if unknown:
        raise ValueError(f"harness.platforms 含未知平台: {unknown}")
    if not platforms:
        raise ValueError("harness.platforms 不能为空")
    if harness.get("mode") not in ("draft", "publish"):
        raise ValueError("harness.mode 只能是 draft 或 publish")
    harness["platforms"] = platforms
    return harness
