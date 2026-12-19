"""检查微信公众号「已发表」与「草稿箱」状态（只读）。

用法:
    python tools/wechat_check.py [--title 关键字] [--token TOKEN] [--profile PATH] [--out DIR]

用途：wechat_sync.py 点发表后页面直接导航导致状态未知时，用它核对文章是否真的已发表，
避免重复发布；也用于核对草稿箱是否残留测试草稿。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = str(ROOT / "browser_data_wechat")

DUMP_JS = r"""() => {
    const items = [...document.querySelectorAll(
        '.weui-desktop-card, .appmsg_item, .publish_item, .weui-desktop-form__control-group, tr'
    )].filter(el => (el.innerText || '').trim().length > 4).slice(0, 40)
      .map(el => ({cls: String(el.className).slice(0, 120),
                   text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 220)}));
    const links = [...document.querySelectorAll('a[href]')]
        .filter(a => a.href.indexOf('mp.weixin.qq.com/s') >= 0 || a.href.indexOf('/s?') >= 0)
        .slice(0, 40)
        .map(a => ({text: (a.innerText || '').trim().slice(0, 120), href: a.href}));
    return {url: location.href, title: document.title, items, links,
            bodyText: (document.body ? document.body.innerText : '').slice(0, 4000)};
}
"""


def load_token(args) -> str:
    if args.token:
        return args.token
    p = ROOT / "outputs" / "wechat" / "editor_url.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        return data.get("token", "")
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default="", help="关键字，用于匹配文章标题")
    ap.add_argument("--token", default="")
    ap.add_argument("--profile", default=os.environ.get("WECHAT_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "wechat"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    token = load_token(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pages = {
        "published": f"https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&begin=0&count=10&token={token}&lang=zh_CN",
        "draft": f"https://mp.weixin.qq.com/cgi-bin/appmsg?begin=0&count=10&t=media/appmsg_list&type=77&action=list_card&token={token}&lang=zh_CN",
    }
    result: dict = {"token": token, "keyword": args.title, "pages": {}}

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=args.profile, headless=False, locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            for key, url in pages.items():
                print(f"=== {key} ===", flush=True)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=90000)
                    page.wait_for_timeout(7000)
                    data = page.evaluate(DUMP_JS)
                    result["pages"][key] = data
                    page.screenshot(path=str(out / f"check_{key}.png"), full_page=False)
                    print(" URL:", data["url"][:140], flush=True)
                    print(" TEXT:", data["bodyText"][:600].replace("\n", " | "), flush=True)
                    for a in data["links"][:10]:
                        print("  LINK:", a["text"][:60], "->", a["href"][:120], flush=True)
                    if args.title:
                        hit = args.title[:14] in data["bodyText"]
                        result["pages"][key]["keyword_hit"] = hit
                        print(f"  KEYWORD_HIT({args.title[:14]}):", hit, flush=True)
                except Exception as exc:
                    result["pages"][key] = {"error": str(exc)}
                    print("  ERROR:", exc, flush=True)

            path = out / "check_result.json"
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print("JSON:", path, flush=True)
            return 0
        finally:
            ctx.close()


if __name__ == "__main__":
    import sys
    sys.exit(main())
