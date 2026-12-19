"""简书写作页 DOM 探针。

用法:
    python tools/jianshu_probe.py [--url URL] [--profile PATH] [--wait SEC] [--wait-login SEC] [--out PATH]

用途：页面改版 / 登录态排查时，先把简书写作页的真实 DOM dump 出来，
为 jianshu_sync.py 的选择器提供依据。只读探测，不会点发布。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "https://www.jianshu.com/writer#/notebooks/56827897/notes/146913758"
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
            text: (el.innerText || '').slice(0, 150),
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
            textareas: q('textarea'),
            editables: q('[contenteditable]'),
            buttons: q('button').filter(x => x.text.length > 0),
            roleButtons: q('[role="button"]'),
            iframes: Array.from(document.querySelectorAll('iframe')).map(f => ({
                src: f.src, id: f.id, cls: String(f.className).slice(0, 200)
            })),
            publishCandidates: Array.from(document.querySelectorAll('button, a, div[role="button"], span'))
                .filter(el => /发布|保存|草稿|提交|下一步|连载/.test(el.innerText || '') && vis(el))
                .slice(0, 50)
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
    ap.add_argument("--wait-login", type=int, default=0, help="等待人工登录最长时间")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "jianshu"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            args.profile, headless=False, channel="chrome",
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(args.wait * 1000)

        if args.wait_login:
            cur = page.url
            need = ("passport.jianshu.com" in cur or "account" in cur or "/sign_in" in cur)
            waited = 0
            while need and waited < args.wait_login:
                print(f"  等待登录... {waited}/{args.wait_login}s", flush=True)
                page.wait_for_timeout(15000)
                waited += 15
                cur = page.url
                need = ("passport.jianshu.com" in cur or "account" in cur or "/sign_in" in cur)
            if need:
                print("  登录超时", flush=True)
            else:
                print(f"  LOGIN_OK after {waited}s", flush=True)
                page.wait_for_timeout(3000)

        data = dump(page)
        out_path = out_dir / "jianshu_probe.json"
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        page.screenshot(path=str(out_dir / "probe.png"), full_page=True)
        print(json.dumps({
            "url": data["url"], "title": data["title"],
            "inputs": len(data["inputs"]), "textareas": len(data["textareas"]),
            "editables": len(data["editables"]), "buttons": len(data["buttons"]),
            "publishCandidates": data["publishCandidates"][:15],
            "bodyText": data["bodyText"][:500],
        }, ensure_ascii=False, indent=2))
        print(f"PROBE: {out_path}")
        ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
