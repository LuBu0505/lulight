"""八平台发布器注册表：脚本、profile 组、环境变量、报告位置。"""
from __future__ import annotations

from blogsync.config import ROOT

PLATFORMS: dict[str, dict] = {
    "zhihu": {
        "label": "知乎",
        "script": "tools/zhihu_publish.py",
        "profile": "main",
        "env": "ZHIHU_PROFILE",
        "report": "outputs/zhihu_publish/{post_id}-report.md",
        "report_kind": "md",
        "login_wait": False,
    },
    "cto51": {
        "label": "51CTO",
        "script": "tools/cto51_sync.py",
        "profile": "main",
        "env": "CTO51_PROFILE",
        "report": "outputs/51cto/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "jianshu": {
        "label": "简书",
        "script": "tools/jianshu_sync.py",
        "profile": "main",
        "env": "JIANSHU_PROFILE",
        "report": "outputs/jianshu/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "csdn": {
        "label": "CSDN",
        "script": "tools/csdn_sync.py",
        "profile": "main",
        "env": "CSDN_PROFILE",
        "report": "outputs/csdn/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "aliyun": {
        "label": "阿里云",
        "script": "tools/aliyun_sync.py",
        "profile": "main",
        "env": "ALIYUN_PROFILE",
        "report": "outputs/aliyun/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "xingqiu": {
        "label": "知识星球",
        "script": "tools/xingqiu_sync.py",
        "profile": "main",
        "env": "XINGQIU_PROFILE",
        "report": "outputs/xingqiu/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "wechat": {
        "label": "微信公众号",
        "script": "tools/wechat_sync.py",
        "profile": "wechat",
        "env": "WECHAT_PROFILE",
        "report": "outputs/wechat/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
    "github": {
        "label": "GitHub Wiki",
        "script": "tools/github_sync.py",
        "profile": "github",
        "env": "GITHUB_PROFILE",
        "report": "outputs/github/{post_id}/report.json",
        "report_kind": "json",
        "login_wait": True,
    },
}

ORDER = ["cto51", "csdn", "github", "jianshu", "zhihu", "wechat", "aliyun", "xingqiu"]

SUCCESS = {"published", "added", "updated", "already_collected", "draft", "fill_only"}
AMBIGUOUS = {
    "submitted_unverified", "unknown", "submitted", "reviewing", "审核中",
    "captcha_seen", "publish_clicked", "pending", "submitted_pending_review",
}
RETRYABLE = {"failed", "error", "timeout", "network_error", "profile_locked"}
PARKED = {
    "need_login", "login_timeout", "captcha", "captcha_required", "manual_required",
    "review_blocked", "retry_exhausted", "skipped", "dry_run",
}
FAILED = RETRYABLE | AMBIGUOUS | PARKED


def report_path(platform: str, post_id: str):
    rel = PLATFORMS[platform]["report"].format(post_id=post_id)
    return ROOT / rel
