"""发布后评价分发：尽力在各平台已发布文章下发一条短评。

仅对明确开放评论的平台尝试；找不到输入框或提交按钮时跳过，
不影响主文章发布结果。
"""
from __future__ import annotations

import re
from pathlib import Path

EDITOR_SELECTORS = [
    "textarea[placeholder*='评论']",
    "textarea[placeholder*='说点什么']",
    "textarea[placeholder*='comment']",
    "textarea[class*='comment']",
    "textarea#comment_content",
    "[contenteditable='true'][class*='comment']",
    "[contenteditable='true'][placeholder*='评论']",
]
SUBMIT_PATTERN = re.compile(r"发表评论|提交评论|发送评论|评论一下|发布评论|发送|评论")


def post_comment(platform: str, url: str, text: str, profile: str | Path, timeout: int = 120) -> dict:
    if not url or not url.startswith("http"):
        return {"platform": platform, "status": "skipped", "detail": "没有可评论的文章地址"}
    profile = str(profile)
    if not Path(profile).is_dir():
        return {"platform": platform, "status": "skipped", "detail": "评论 profile 不存在"}

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return {"platform": platform, "status": "skipped", "detail": f"缺少 playwright: {exc}"}

    with sync_playwright() as pw:
        ctx = None
        try:
            ctx = pw.chromium.launch_persistent_context(
                profile,
                headless=False,
                channel="chrome",
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=min(90000, timeout * 1000))
            page.wait_for_timeout(3000)

            editor = None
            for selector in EDITOR_SELECTORS:
                locator = page.locator(selector)
                if locator.count() > 0 and locator.first.is_visible():
                    editor = locator.first
                    break
            if editor is None:
                return {"platform": platform, "status": "skipped", "detail": "未找到评论输入框"}

            try:
                editor.fill(text)
            except Exception:
                editor.click()
                page.keyboard.type(text)

            button = None
            for role in ("button", "link"):
                locator = page.get_by_role(role, name=SUBMIT_PATTERN)
                if locator.count() > 0 and locator.first.is_visible():
                    button = locator.first
                    break
            if button is None:
                return {"platform": platform, "status": "skipped", "detail": "未找到评论提交按钮"}

            button.click()
            page.wait_for_timeout(2500)
            return {"platform": platform, "status": "posted", "detail": ""}
        except Exception as exc:
            return {
                "platform": platform,
                "status": "failed",
                "detail": f"{type(exc).__name__}: {str(exc)[:200]}",
            }
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
