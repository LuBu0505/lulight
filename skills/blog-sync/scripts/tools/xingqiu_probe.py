"""知识星球写作页 DOM 探针（只读，不点发布）。

用法:
    python tools/xingqiu_probe.py [--url URL] [--profile PATH] [--wait SEC] [--wait-login SEC]

用途：页面改版 / 登录态排查时 dump 写作页真实 DOM，为 xingqiu_sync.py 的选择器提供依据。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "https://wx.zsxq.com/article?groupId=51114241218584"
DEFAULT_PROFILE = str(ROOT / "browser_data")


def dump(page) -> dict:
    return page.evaluate(
        """() => {
        const vis = el => {
            const r = el.getBoundingClientRect();
            const s = getComputedStyle(el);
            return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
        };
        const desc = el => ({
            tag: el.tagName.toLowerCase(),
            outer: (el.outerHTML || '').slice(0, 600),
            text: (el.innerText || '').slice(0, 160),
            placeholder: el.getAttribute('placeholder'),
            id: el.id,
            cls: el.className && String(el.className).slice(0, 200),
            visible: vis(el),
        });
        const q = sel => Array.from(document.querySelectorAll(sel)).map(desc);
        return {
            url: location.href,
            title: document.title,
            readyState: document.readyState,
            inputs: q('input'),
            textareas: q('textarea'),
            editables: q('[contenteditable]'),
            buttons: q('button'),
            roleButtons: q('[role="button"]'),
            iframes: Array.from(document.querySelectorAll('iframe')).map(f => ({
                src: f.src, id: f.id, cls: String(f.className).slice(0, 200)
            })),
            publishCandidates: Array.from(document.querySelectorAll('button, a, div[role="button"], span'))
                .filter(el => /发布|保存|草稿|提交|预览|下一步|发表/.test(el.innerText || '') && vis(el))
                .slice(0, 60)
                .map(el => ({tag: el.tagName.toLowerCase(), text: (el.innerText || '').slice(0, 80),
                             cls: String(el.className).slice(0, 200), outer: (el.outerHTML || '').slice(0, 400)})),
            bodyText: (document.body.innerText || '').slice(0, 5000),
        };
    }"""
    )


def prepare_qr(page) -> bool:
    """登录页自动勾选协议并展开二维码，返回是否处于登录页。"""
    if "/login" not in page.url:
        return False
    try:
        if page.locator(".protocol").count() > 0:
            page.locator(".protocol").first.click(timeout=5000)
            page.wait_for_timeout(500)
        qr = page.locator(".get-qr-btn")
        if qr.count() > 0:
            qr.first.click(timeout=5000)
            page.wait_for_timeout(3000)
    except Exception as exc:
        print(f"  [二维码展开失败] {exc}", flush=True)
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--profile", default=os.environ.get("XINGQIU_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--wait", type=int, default=10, help="页面加载后等待秒数")
    ap.add_argument("--wait-login", type=int, default=0, help="等待人工登录的最长秒数")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "xingqiu"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=args.profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        messages: list[str] = []
        page.on("console", lambda m: messages.append(f"{m.type}: {m.text[:300]}") if m.type == "error" else None)
        try:
            page.goto(args.url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(args.wait * 1000)

            on_login = prepare_qr(page)
            logged = "zsxq.com" in page.url and "/login" not in page.url
            if on_login:
                qr_shot = out_dir / "login_qr.png"
                page.screenshot(path=str(qr_shot), full_page=True)
                print(f"QR_SCREENSHOT: {qr_shot}", flush=True)

            if args.wait_login and not logged:
                print("NOT_LOGGED_IN：请在弹出的浏览器窗口中使用知识星球 App 扫码登录。", flush=True)
                print(f"最长等待 {args.wait_login} 秒，登录成功后脚本自动继续。", flush=True)
                waited = 0
                while waited < args.wait_login:
                    page.wait_for_timeout(3000)
                    waited += 3
                    try:
                        state = page.evaluate("() => location.href")
                        logged = "zsxq.com" in state and "/login" not in state
                        if logged:
                            print(f"LOGIN_OK after {waited}s, url={state}", flush=True)
                            page.wait_for_timeout(5000)
                            break
                    except Exception:
                        pass
                    if waited % 15 == 0:
                        print(f"  等待登录中... {waited}/{args.wait_login}s", flush=True)
                if not logged:
                    print("LOGIN_TIMEOUT：未检测到登录完成。", flush=True)
            elif on_login and not args.wait_login:
                print("NOT_LOGGED_IN：当前停在登录页，请加 --wait-login 600 后扫码。", flush=True)

            data = dump(page)
            data["logged_in"] = logged
            shot = out_dir / "xingqiu_probe.png"
            page.screenshot(path=str(shot), full_page=True)
            data["console_errors"] = messages[:20]
            data["screenshot"] = str(shot)
            path = out_dir / "xingqiu_probe.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

            print("URL:", data["url"])
            print("TITLE:", data["title"])
            print("INPUTS:", len(data["inputs"]), "TEXTAREAS:", len(data["textareas"]),
                  "EDITABLES:", len(data["editables"]), "IFRAMES:", len(data["iframes"]))
            print("BODY TEXT:", data["bodyText"][:800])
            print("PUBLISH CANDIDATES:")
            for item in data["publishCandidates"]:
                print("  -", item["tag"], repr(item["text"]), item["cls"][:80])
            print("JSON:", path)
            print("PNG:", shot)
        finally:
            ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
