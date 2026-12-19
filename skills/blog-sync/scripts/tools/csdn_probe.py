"""CSDN 写作页 DOM 探针。

打开 https://mp.csdn.net/mp_blog/creation/editor，未登录时跳到 passport 登录页等待
人工登录（检测 UserName cookie），登录后回到写作页 dump 标题框 / 正文编辑器 /
按钮 / 标签输入框，并截图，供 csdn_sync.py 定位选择器。

用法:
    python tools/csdn_probe.py                  # 探测并截图
    python tools/csdn_probe.py --wait-login 900 # 未登录时等待人工登录（默认 900s）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDITOR_URL = "https://mp.csdn.net/mp_blog/creation/editor"
LOGIN_URL = "https://passport.csdn.net/login"

DUMP_JS = r"""() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const desc = (el) => ({
    tag: el.tagName.toLowerCase(),
    id: el.id || '',
    cls: (el.className && String(el.className).slice(0, 140)) || '',
    name: el.getAttribute('name') || '',
    type: el.getAttribute('type') || '',
    placeholder: el.getAttribute('placeholder') || '',
    role: el.getAttribute('role') || '',
    ce: el.getAttribute('contenteditable') || '',
    maxlength: el.getAttribute('maxlength') || '',
    visible: vis(el),
    text: (el.innerText || '').trim().slice(0, 40),
  });
  const inputs = Array.from(document.querySelectorAll(
    'input, textarea, [contenteditable="true"], [contenteditable=""], [role="textbox"]'
  )).map(desc);
  const buttons = Array.from(document.querySelectorAll(
    'button, a[role="button"], .btn, [class*="btn"], [class*="toolbar"] li, [class*="menu"] li, [class*="switch"]'
  )).filter(vis).map(desc).filter(b => b.text || b.cls);
  // 编辑器候选容器：id/class 里带 editor / md / content / cledit
  const containers = Array.from(document.querySelectorAll('div[id], div[class]'))
    .filter(el => /editor|cledit|markdown|\bmd\b|preview|write|content/i.test((el.id || '') + ' ' + (el.className || '')))
    .filter(vis).slice(0, 60).map(desc);
  const iframes = Array.from(document.querySelectorAll('iframe')).map(el => ({src: el.src, cls: String(el.className).slice(0,60), visible: vis(el)}));
  return {
    url: location.href,
    title: document.title,
    bodyText: (document.body.innerText || '').slice(0, 1500),
    inputs, buttons: buttons.slice(0, 140), containers, iframes,
    editableCount: document.querySelectorAll('[contenteditable="true"]').length,
    textareaCount: document.querySelectorAll('textarea').length,
  };
}"""


def logged_in(ctx) -> bool:
    names = {c.get("name") for c in ctx.cookies()}
    return "UserName" in names or "UserToken" in names


def wait_login(ctx, page, seconds: int) -> bool:
    if logged_in(ctx):
        return True
    if seconds <= 0:
        return False
    print("NOT_LOGGED_IN: 请在打开的浏览器窗口中登录 CSDN（扫码或账号密码）。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后自动继续探测。", flush=True)
    try:
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    except Exception:
        pass
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            if logged_in(ctx):
                print(f"LOGIN_OK after {waited}s", flush=True)
                return True
        except Exception:
            pass
        if waited % 15 == 0:
            print(f"  等待登录... {waited}/{seconds}s", flush=True)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--switch-md", action="store_true", help="点击「使用 MD 编辑器」后探测")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "csdn"))
    ap.add_argument("--profile", default=os.environ.get("CSDN_PROFILE", ""))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    profile = args.profile or str(ROOT / "browser_data")

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1600, "height": 1000},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)

            if not wait_login(ctx, page, args.login_wait):
                print("FAIL: 登录超时，未探测。", flush=True)
                return 2

            page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(7000)

            if args.switch_md:
                sw = page.locator("a.cke_button__switchmarkdown, [title*='MD 编辑器']")
                if sw.count() > 0:
                    sw.first.click(timeout=8000)
                    print("CLICKED: 使用 MD 编辑器", flush=True)
                    page.wait_for_timeout(8000)
                else:
                    print("WARN: 未找到「使用 MD 编辑器」按钮", flush=True)

            info = page.evaluate(DUMP_JS)
            print("URL:", info["url"])
            print("TITLE:", info["title"])
            print("EDITABLE:", info["editableCount"], "TEXTAREA:", info["textareaCount"])
            print("\n=== INPUTS ===")
            for it in info["inputs"]:
                print(json.dumps(it, ensure_ascii=False))
            print("\n=== CONTAINERS ===")
            for it in info["containers"]:
                print(json.dumps(it, ensure_ascii=False))
            print("\n=== BUTTONS ===")
            for it in info["buttons"]:
                print(json.dumps(it, ensure_ascii=False))
            print("\n=== IFRAMES ===")
            for it in info["iframes"]:
                print(json.dumps(it, ensure_ascii=False))
            print("\n=== BODY TEXT (head) ===")
            print(info["bodyText"][:1000])

            page.screenshot(path=str(out / "probe_01.png"), full_page=False)
            (out / "csdn_probe.json").write_text(
                json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print("\nSAVED:", out / "csdn_probe.json", out / "probe_01.png")
        finally:
            ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
