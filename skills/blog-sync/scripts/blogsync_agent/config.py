"""博文分身 Agent 配置加载。

复用 config/config.yaml 的 cnblogs / browser / harness 段，并读取新增的 agent 段。
所有路径仍以项目根目录为基准，账号密码一律不入配置。
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "blog_name": "lulight",
    "max_pages": 2,
    "limit": 1,
    "mode": "publish",
    "login_wait": 900,
    # 认证不通过的平台：打开可见浏览器等待人工登录/卡点的时长（秒，默认 10 分钟）
    "manual_login_wait": 600,
    "timeout": 1800,
    "parallel": 8,
    "seen_file": "outputs/agent/seen.json",
    "run_dir": "outputs/agent/runs",
    "profile_dir": "outputs/agent/profiles",
    "preflight": True,
    "retry": {
        "max_attempts": 2,
        "base_delay": 60,
        "max_delay": 900,
        "jitter": 0.2,
        "lock_ttl": 3600,
        "verify_after": 45,
        "verify_attempts": 2,
        "verify_interval": 30,
    },
    "comment": {
        "enabled": True,
        "platforms": ["zhihu", "jianshu", "cto51", "csdn", "aliyun", "xingqiu"],
        "timeout": 120,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _resolve(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def load_agent_config(path: str | Path | None = None) -> tuple[dict, dict, dict]:
    """返回 (agent 配置, harness 配置, 原始完整配置)。"""
    config_path = Path(path) if path else ROOT / "config" / "config.yaml"
    raw: dict = {}
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw = loaded

    from blogsync.config import load_config as load_harness_config

    harness = load_harness_config(config_path)
    agent = _deep_merge(DEFAULTS, raw.get("agent") or {})
    agent["blog_name"] = str(
        (raw.get("cnblogs") or {}).get("blog_name") or agent["blog_name"]
    )
    agent["seen_path"] = _resolve(agent["seen_file"])
    agent["run_path"] = _resolve(agent["run_dir"])
    agent["profile_path"] = _resolve(agent["profile_dir"])
    agent["pending_path"] = _resolve(agent.get("pending_file", "outputs/agent/pending.json"))
    agent["article_path"] = _resolve(harness["article_dir"])
    agent["_state_path"] = _resolve(harness["state_file"])
    return agent, harness, raw
