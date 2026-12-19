#!/usr/bin/env python3
"""微信公众平台人工扫码登录（保持浏览器打开，登录成功后保存 profile 退出）。

用法:
    python tools/wechat_login.py [--wait 300]

打开微信公众平台登录页 -> 展示二维码 -> 等待人工扫码 -> 检测登录成功 -> 关闭。
"""
import argparse, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGIN_URL = "https://mp.weixin.qq.com/"
PROFILE = str(ROOT / "browser_data_wechat")
OUT = ROOT / "outputs" / "wechat"


def is_login_page(page) -> bool:
    url = page.url or ""
    markers = ("bizlogin", "loginpage", "startlogin", "/cgi-bin/login", "action=login")
    if any(m in url for m in markers):
        return True
    try:
        t = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 800)")
        return any(k in t for k in ("扫码登录", "微信扫一扫", "扫描二维码登录", "登录微信公众平台"))
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=300)
    ap.add_argument("--profile", default=PROFILE)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            args.profile, headless=False, locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(4000)

        if not is_login_page(page):
            # 可能已登录但停在「登录超时」提示页，强制跳登录入口
            page.goto("https://mp.weixin.qq.com/cgi-bin/loginpage?t=wxm2-login&lang=zh_CN",
                      wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(4000)

        try:
            page.screenshot(path=str(OUT / "login_qr.png"), full_page=True)
            print(f"QR_SCREENSHOT: {OUT / 'login_qr.png'}", flush=True)
        except Exception:
            pass
        print("请用手机微信扫码登录公众号后台。浏览器窗口已保持打开。", flush=True)
        print(f"最长等待 {args.wait} 秒，检测到登录成功后自动关闭。", flush=True)

        deadline = time.time() + args.wait
        while time.time() < deadline:
            page.wait_for_timeout(3000)
            try:
                url = page.url or ""
                body = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 1000)")
                # 登录成功：URL 带有效 token 且不再是登录页
                has_token = "token=" in url
                no_login_text = all(k not in body for k in
                                    ("扫码登录", "登录超时", "请重新登录", "微信扫一扫"))
                if has_token and not is_login_page(page) and no_login_text:
                    print(f"LOGIN_OK: {url[:160]}", flush=True)
                    page.wait_for_timeout(3000)
                    # 关键：editor_url.json 必须是 appmsg 编辑器 URL，不能是 home 首页，
                    # 否则 wechat_sync 用 home URL 重建后打不开 ProseMirror 编辑器。
                    token = ""
                    try:
                        from urllib.parse import parse_qs, urlparse
                        token = (parse_qs(urlparse(url).query).get("token") or [""])[0]
                    except Exception:
                        pass
                    editor_url = (
                        "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2"
                        "&action=edit&isNew=1&type=77&createType=0"
                        f"&token={token}&lang=zh_CN&timestamp={int(time.time()*1000)}"
                    )
                    __import__("json").dump(
                        {"editor_url": editor_url},
                        open(OUT / "editor_url.json", "w", encoding="utf-8"),
                        ensure_ascii=False)
                    ctx.close()
                    return 0
            except Exception:
                pass
        print("LOGIN_TIMEOUT：未检测到登录完成。", flush=True)
        ctx.close()
        return 2


if __name__ == "__main__":
    sys.exit(main())
