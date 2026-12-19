"""GitHub Wiki 新建页 DOM 探针（支持等待人工登录）。

用途：页面改版时 dump 标题框、Markdown 编辑器、保存按钮的真实选择器。
未登录时打开可见浏览器并直接跳到 GitHub 登录页（带 return_to，登录成功自动回编辑页），
等待人工登录，登录成功后自动 dump 编辑器 DOM。

重要：GitHub 的 ``logged_in`` / ``user_session`` 是 HttpOnly Cookie，``document.cookie``
读不到，必须用 CDP ``context.cookies()`` 判断登录态，否则会误判。

用法:
    python tools/github_probe.py                      # 快速探测（不等登录）
    python tools/github_probe.py --wait-login 900    # 未登录时等待人工登录

环境变量:
    GITHUB_PROFILE   覆盖 Playwright 持久化 profile 目录（默认 browser_data_github）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
NEW_URL = "https://github.com/LuBu0505/My-Code/wiki/_new"

DUMP_JS = r"""() => {
  let cookie = '';
  try { cookie = document.cookie || ''; } catch (e) { cookie = ''; }
  const txt = s => (s || '').trim().replace(/\s+/g, ' ').slice(0, 160);
  const attrs = el => ({
    tag: el.tagName.toLowerCase(),
    id: el.id || '',
    name: el.getAttribute('name') || '',
    type: el.getAttribute('type') || '',
    placeholder: el.getAttribute('placeholder') || '',
    cls: ((el.className && el.className.toString()) || '').slice(0, 160),
    text: txt(el.innerText || el.value || ''),
    value: (el.value || '').slice(0, 100),
    outer: (el.outerHTML || '').slice(0, 500),
    visible: !!(el.getClientRects && el.getClientRects().length),
  });
  return {
    url: location.href,
    pageTitle: document.title,
    cookieSample: cookie.slice(0, 400),
    inputs: Array.from(document.querySelectorAll('input')).map(attrs).slice(0, 50),
    textareas: Array.from(document.querySelectorAll('textarea')).map(attrs).slice(0, 20),
    buttons: Array.from(document.querySelectorAll('button, input[type=submit], a.btn, [role=button]')).map(attrs).slice(0, 50),
    editables: Array.from(document.querySelectorAll('[contenteditable]')).map(attrs).slice(0, 20),
    forms: Array.from(document.querySelectorAll('form')).map(f => ({
      action: f.getAttribute('action') || '', method: f.getAttribute('method') || '',
      id: f.id || '', cls: ((f.className && f.className.toString()) || '').slice(0, 120),
      outer: (f.outerHTML || '').slice(0, 800),
    })).slice(0, 12),
    headings: Array.from(document.querySelectorAll('h1,h2,h3')).map(h => txt(h.innerText)).slice(0, 20),
    bodyTextHead: (document.body && document.body.innerText || '').slice(0, 1500),
  };
}"""

EDITOR_READY_JS = r"""() => {
  try {
    return /\/wiki\/(?:_new|[^\/]+\/_edit)/.test(location.pathname) &&
           !!document.querySelector('textarea, [contenteditable="true"], .cm-editor');
  } catch (e) { return false; }
}"""


def auth_state(ctx) -> dict:
    """用 CDP 读完整 Cookie（含 HttpOnly）判断 GitHub 登录态。"""
    try:
        cookies = ctx.cookies()
    except Exception as exc:
        return {"ok": False, "logged_in": False, "user_session": False, "error": str(exc)}
    gh = [c for c in cookies if "github.com" in (c.get("domain") or "")]
    val = {c["name"]: c["value"] for c in gh}
    logged_in = val.get("logged_in") == "yes"
    user_session = bool(val.get("user_session"))
    return {
        "ok": logged_in or user_session,
        "logged_in": logged_in,
        "user_session": user_session,
        "logged_in_value": val.get("logged_in", ""),
    }


def editor_ready(page) -> bool:
    try:
        return bool(page.evaluate(EDITOR_READY_JS))
    except Exception:
        return False


def goto_retry(page, url: str, attempts: int = 3) -> bool:
    """GitHub 偶发 ERR_CONNECTION_TIMED_OUT，重试导航并避开 chrome-error 页面。"""
    for i in range(attempts):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(1500)
            if "chrome-error://" not in page.url:
                return True
        except Exception as exc:
            print(f"  [goto retry {i + 1}/{attempts}] {type(exc).__name__}: {str(exc)[:90]}", flush=True)
        page.wait_for_timeout(2500)
    return False


def snapshot(page, out: Path, name: str) -> None:
    try:
        page.screenshot(path=str(out / name), full_page=True)
    except Exception as exc:
        print(f"  [screenshot failed] {exc}", flush=True)


def safe_dump(page) -> dict:
    try:
        return page.evaluate(DUMP_JS)
    except Exception as exc:
        return {"dump_error": str(exc)[:300], "url": getattr(page, "url", "")}


def wait_login(page, ctx, seconds: int, out: Path, new_url: str) -> bool:
    if editor_ready(page):
        return True
    if seconds <= 0:
        return False

    # 直接打开登录页，return_to 让 GitHub 登录成功后自动跳回 Wiki 编辑器
    login_url = "https://github.com/login?return_to=" + quote(new_url, safe="")
    if not goto_retry(page, login_url):
        print("  [warn] 登录页加载失败，仍继续等待人工登录。", flush=True)

    print("NOT_LOGGED_IN：请在弹出的浏览器窗口中完成 GitHub 登录。", flush=True)
    print("  已自动打开登录页；如出现设备验证 / 2FA，请一并完成。", flush=True)
    print("  该窗口使用独立 browser_data_github profile，不复用你日常 Chrome 登录态。", flush=True)
    print(f"  登录成功后脚本自动回 Wiki 编辑页并继续，最长等待 {seconds} 秒。", flush=True)
    snapshot(page, out, "login_required.png")

    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        auth = auth_state(ctx)
        if auth["ok"]:
            # 登录态已建立：若页面还没回到编辑器，主动导航回去
            if not editor_ready(page):
                goto_retry(page, new_url)
            for _ in range(12):
                if editor_ready(page):
                    print(f"LOGIN_OK after {waited}s "
                          f"(logged_in={auth['logged_in_value']}, user_session={auth['user_session']})", flush=True)
                    return True
                page.wait_for_timeout(1000)
        if waited % 15 == 0:
            try:
                cur = page.url
            except Exception:
                cur = "?"
            print(f"  等待登录... {waited}/{seconds}s url={cur[:90]}", flush=True)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="GitHub Wiki 新建页 DOM 探针")
    ap.add_argument("--url", default=NEW_URL, help="Wiki 新建页 URL")
    ap.add_argument("--wait-login", type=int, default=0, help="未登录时等待人工登录秒数")
    ap.add_argument("--profile", default=os.environ.get("GITHUB_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "github"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    profile = args.profile or str(ROOT / "browser_data_github")
    print(f"PROFILE: {profile}", flush=True)
    print(f"URL: {args.url}", flush=True)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            if not goto_retry(page, args.url):
                print("WARN: 初始页面加载失败，尝试继续。", flush=True)
            page.wait_for_timeout(4000)
            initial = safe_dump(page)
            initial["auth"] = auth_state(ctx)
            (out / "github_probe_initial.json").write_text(
                json.dumps(initial, ensure_ascii=False, indent=2), encoding="utf-8")
            snapshot(page, out, "probe_initial.png")
            print(f"INITIAL: url={initial.get('url')} auth={initial['auth']} "
                  f"textareas={len(initial.get('textareas', []))} "
                  f"inputs={len(initial.get('inputs', []))}", flush=True)

            ready = wait_login(page, ctx, args.wait_login, out, args.url)
            if not ready:
                print("LOGIN_REQUIRED：仍未检测到登录/编辑器，仅保存当前探测结果。", flush=True)
            else:
                page.wait_for_timeout(2000)

            final = safe_dump(page)
            final["auth"] = auth_state(ctx)
            final["editor_ready"] = editor_ready(page)
            (out / "github_probe.json").write_text(
                json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
            snapshot(page, out, "probe_logged_in.png")
            print(f"FINAL: url={final.get('url')} editor_ready={final['editor_ready']}", flush=True)
            print(f"  inputs={len(final.get('inputs', []))} textareas={len(final.get('textareas', []))} "
                  f"buttons={len(final.get('buttons', []))} editables={len(final.get('editables', []))} "
                  f"forms={len(final.get('forms', []))}", flush=True)
            print(f"PROBE_JSON: {out / 'github_probe.json'}", flush=True)
            return 0 if ready else 2
        except Exception as exc:
            print(f"ERROR: {exc}", flush=True)
            return 3
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
