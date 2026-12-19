"""阿里云开发者社区写作页 DOM 探针。

用法:
    python tools/aliyun_probe.py [--url URL] [--profile PATH] [--wait SEC] [--out PATH]

用途：页面改版 / 登录态排查时，先把写作页的真实 DOM 结构 dump 出来，
为 aliyun_sync.py 的选择器提供依据。脚本只做只读探测，不会点发布。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "https://developer.aliyun.com/article/new?spm=a2c6h.13046898.sub-nav-developer-custom.d_custom_3.4efb6ffaENfzwj#/"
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
            outer: (el.outerHTML || '').slice(0, 500),
            text: (el.innerText || '').slice(0, 120),
            placeholder: el.getAttribute('placeholder'),
            id: el.id,
            cls: el.className && String(el.className).slice(0, 200),
            visible: vis(el),
        });
        const q = sel => Array.from(document.querySelectorAll(sel)).map(desc).filter(x => x.visible);
        return {
            url: location.href,
            title: document.title,
            readyState: document.readyState,
            inputs: q('input'),
            selects: Array.from(document.querySelectorAll('select')).map(el => ({
                outer: (el.outerHTML || '').slice(0, 600),
                value: el.value,
                visible: vis(el),
            })),
            textareas: q('textarea'),
            editables: q('[contenteditable]'),
            buttons: q('button').filter(x => x.text.length > 0 || x.outer.includes('button')),
            roleButtons: q('[role="button"]'),
            iframes: Array.from(document.querySelectorAll('iframe')).map(f => ({
                src: f.src, id: f.id, cls: String(f.className).slice(0, 200)
            })),
            publishCandidates: Array.from(document.querySelectorAll('button, a, div[role="button"], span'))
                .filter(el => /发布|保存|草稿|提交|预览|下一/.test(el.innerText || '') && vis(el))
                .slice(0, 40)
                .map(el => ({tag: el.tagName.toLowerCase(), text: (el.innerText || '').slice(0, 80),
                             cls: String(el.className).slice(0, 200), outer: (el.outerHTML || '').slice(0, 300)})),
            bodyText: (document.body.innerText || '').slice(0, 3000),
        };
    }"""
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--profile", default=DEFAULT_PROFILE)
    ap.add_argument("--wait", type=int, default=8, help="页面加载后等待秒数")
    ap.add_argument("--wait-login", type=int, default=0,
                    help="等待人工登录的最长秒数；检测 URL 离开账号域且出现编辑器元素")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "aliyun"))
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
        page.on("console", lambda m: messages.append(f"{m.type}: {m.text[:200]}") if m.type == "error" else None)
        try:
            page.goto(args.url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(args.wait * 1000)

            logged = "account.aliyun.com/login" not in page.url
            if args.wait_login and not logged:
                print("NOT_LOGGED_IN：请在弹出的浏览器窗口中完成阿里云登录（手机号/账号密码/扫码均可）。")
                print(f"最长等待 {args.wait_login} 秒，登录成功后脚本会自动继续。", flush=True)
                deadline = args.wait_login
                waited = 0
                while waited < deadline:
                    page.wait_for_timeout(3000)
                    waited += 3
                    try:
                        state = page.evaluate(
                            """() => ({
                                url: location.href,
                                editors: document.querySelectorAll('textarea,[contenteditable="true"],input').length,
                            })"""
                        )
                        logged = ("account.aliyun.com/login" not in state["url"]
                                  and state["editors"] > 0)
                        if logged:
                            print(f"LOGIN_OK after {waited}s, url={state['url']}", flush=True)
                            page.wait_for_timeout(3000)
                            break
                    except Exception:
                        pass
                    if waited % 15 == 0:
                        print(f"  等待登录中... {waited}/{deadline}s", flush=True)
                if not logged:
                    print("LOGIN_TIMEOUT：未检测到登录完成。", flush=True)

            data = dump(page)
            data["logged_in"] = logged
            shot = out_dir / "aliyun_probe.png"
            page.screenshot(path=str(shot), full_page=True)
            data["console_errors"] = messages[:20]
            data["screenshot"] = str(shot)
            path = out_dir / "aliyun_probe.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

            print("URL:", data["url"])
            print("TITLE:", data["title"])
            print("INPUTS:", len(data["inputs"]), "TEXTAREAS:", len(data["textareas"]),
                  "EDITABLES:", len(data["editables"]), "IFRAMES:", len(data["iframes"]))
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
