"""微信公众号图文编辑器 DOM 探针（只读，绝不点击发布/保存）。

用法:
    python tools/wechat_probe.py [--url URL] [--profile PATH] [--wait SEC] [--wait-login SEC]

用途：微信后台改版频繁，且正文编辑器是 iframe（UEditor / ProseMirror）。
本脚本打开写作页 -> 检测登录态 -> 未登录时截二维码并等待人工扫码 ->
登录后 dump 主页面与所有 iframe 的真实 DOM，为 wechat_sync.py 的选择器提供依据，
并把「最终可用的编辑器 URL（含有效 token）」写入 editor_url.json 供发布器复用。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = (
    "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit"
    "&isNew=1&type=77&createType=0&token=1427214665&lang=zh_CN"
    "&timestamp=1796736654728"
)
DEFAULT_PROFILE = str(ROOT / "browser_data")
LOGIN_MARKERS = ("bizlogin", "loginpage", "startlogin", "/cgi-bin/login", "action=login")

DUMP_JS = r"""() => {
    const vis = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
    };
    const desc = el => ({
        tag: el.tagName.toLowerCase(),
        outer: (el.outerHTML || '').slice(0, 700),
        text: (el.innerText || el.textContent || '').slice(0, 160),
        placeholder: el.getAttribute('placeholder'),
        id: el.id,
        name: el.getAttribute('name'),
        type: el.getAttribute('type'),
        cls: el.className && String(el.className).slice(0, 200),
        visible: vis(el),
    });
    const q = sel => Array.from(document.querySelectorAll(sel)).map(desc);
    const all = Array.from(document.querySelectorAll('button, a, div[role="button"], span, input[type="button"], input[type="submit"]'));
    const pick = re => all.filter(el => re.test(el.innerText || el.value || '') && vis(el))
        .slice(0, 80)
        .map(el => ({tag: el.tagName.toLowerCase(), text: (el.innerText || el.value || '').slice(0, 80),
                     cls: String(el.className).slice(0, 160), id: el.id,
                     outer: (el.outerHTML || '').slice(0, 400)}));
    return {
        url: location.href,
        title: document.title,
        readyState: document.readyState,
        inputs: q('input'),
        textareas: q('textarea'),
        editables: q('[contenteditable]'),
        buttons: q('button'),
        iframes: Array.from(document.querySelectorAll('iframe')).map(f => ({
            src: f.src, id: f.id, name: f.name, cls: String(f.className).slice(0, 200)
        })),
        publishCandidates: pick(/发布|保存|草稿|预览|下一步|群发|发表|定时/),
        settingCandidates: pick(/封面|摘要|原创|作者|声明|转载/),
        bodyText: (document.body ? document.body.innerText : '').slice(0, 6000),
    };
}
"""


def is_login_page(page) -> bool:
    url = page.url or ""
    if any(m in url for m in LOGIN_MARKERS):
        return True
    try:
        return page.evaluate(
            """() => {
                const t = document.body ? document.body.innerText.slice(0, 800) : '';
                return /扫码登录|微信扫一扫|扫描二维码登录|登录微信公众平台/.test(t);
            }"""
        )
    except Exception:
        return False


def token_of(url: str) -> str:
    return (parse_qs(urlparse(url).query).get("token") or [""])[0]


def editor_url_with_token(base: str, token: str) -> str:
    if not token:
        return base
    p = urlparse(base)
    q = parse_qs(p.query)
    q["token"] = [token]
    q.pop("timestamp", None)  # 旧 timestamp 会过期，重新打开写作页时必须去掉
    return urlunparse(p._replace(query=urlencode(q, doseq=True)))


def dump(page) -> dict:
    main = page.evaluate(DUMP_JS)
    frames: list[dict] = []
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        try:
            d = frame.evaluate(DUMP_JS)
            d["frame_url"] = frame.url
            d["frame_name"] = frame.name
            frames.append(d)
        except Exception as exc:
            frames.append({"frame_url": frame.url, "frame_name": frame.name, "error": str(exc)[:200]})
    return {"main": main, "frames": frames}


def wait_login(page, seconds: int, out: Path) -> bool:
    if not is_login_page(page):
        return True
    shot = out / "login_qr.png"
    try:
        page.screenshot(path=str(shot), full_page=True)
        print(f"QR_SCREENSHOT: {shot}", flush=True)
    except Exception as exc:
        print(f"  [二维码截图失败] {exc}", flush=True)
    print("NOT_LOGGED_IN：请在弹出的浏览器窗口中用微信扫码登录公众号后台。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后脚本自动继续，请不要关闭浏览器窗口。", flush=True)
    waited = 0
    last_url = ""
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            url = page.url or ""
            if url != last_url:
                print(f"  URL_CHANGE: {url[:180]}", flush=True)
                last_url = url
            if not is_login_page(page):
                print(f"LOGIN_OK after {waited}s, url={url[:180]}", flush=True)
                page.wait_for_timeout(4000)
                return True
        except Exception as exc:
            print(f"  [检测异常] {exc}", flush=True)
        if waited % 30 == 0:
            print(f"  等待扫码中... {waited}/{seconds}s", flush=True)
    print("LOGIN_TIMEOUT：未检测到登录完成。", flush=True)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--profile", default=os.environ.get("WECHAT_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--wait", type=int, default=8, help="页面加载后等待秒数")
    ap.add_argument("--wait-login", type=int, default=0, help="等待人工扫码的最长秒数")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "wechat"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=args.profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text[:300]}") if m.type == "error" else None)
        try:
            print(f"OPEN: {args.url}", flush=True)
            page.goto(args.url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(args.wait * 1000)

            logged = wait_login(page, args.wait_login, out)
            if not logged:
                print("FAIL: 停在登录页，未取得编辑器 DOM。", flush=True)
                return 2

            # 登录后常跳到 home 首页；用最新 token 重新打开写作页
            token = token_of(page.url) or token_of(args.url)
            target = args.url if "appmsg_edit" in (page.url or "") else editor_url_with_token(args.url, token)
            if "appmsg_edit" not in (page.url or ""):
                print(f"REOPEN_EDITOR: {target}", flush=True)
                page.goto(target, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(args.wait * 1000)

            data = dump(page)
            data["logged_in"] = True
            data["editor_url"] = page.url
            data["token"] = token_of(page.url) or token
            data["console_errors"] = errors[:20]
            shot = out / "wechat_probe.png"
            page.screenshot(path=str(shot), full_page=True)
            data["screenshot"] = str(shot)
            path = out / "wechat_probe.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            (out / "editor_url.json").write_text(
                json.dumps({"editor_url": page.url, "token": data["token"],
                            "profile": args.profile, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            m = data["main"]
            print("URL:", m["url"], flush=True)
            print("TITLE:", m["title"], flush=True)
            print("INPUTS:", len(m["inputs"]), "TEXTAREAS:", len(m["textareas"]),
                  "EDITABLES:", len(m["editables"]), "IFRAMES:", len(m["iframes"]), flush=True)
            print("FRAMES:", len(data["frames"]), flush=True)
            print("BODY TEXT:", m["bodyText"][:900].replace("\n", " | "), flush=True)
            print("PUBLISH CANDIDATES:", flush=True)
            for item in m["publishCandidates"]:
                print("  -", item["tag"], repr(item["text"]), item["cls"][:70], flush=True)
            print("SETTING CANDIDATES:", flush=True)
            for item in m["settingCandidates"]:
                print("  -", item["tag"], repr(item["text"]), item["cls"][:70], flush=True)
            print("JSON:", path, flush=True)
            print("PNG:", shot, flush=True)
            return 0
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
