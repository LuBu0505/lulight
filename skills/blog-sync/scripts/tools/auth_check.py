#!/usr/bin/env python3
"""集中检查八个发布平台的登录态（按 profile 分组，多个浏览器上下文）。

用法:
    python tools/auth_check.py [--wait-login N] [--only zhihu,csdn,...]

profile 分组（与 blog-sync-all skill 一致）：
    browser_data         知乎、51CTO、阿里云、简书、知识星球、CSDN
    browser_data_wechat  微信公众号
    browser_data_github  GitHub Wiki

检测逻辑与各发布脚本/probe 保持一致。输出 outputs/auth_check/report.json + 每平台截图。
"""
import argparse, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

# profile 组标记
P_MAIN = "main"
P_WECHAT = "wechat"
P_GITHUB = "github"

PLATFORMS = [
    {"key": "zhihu",   "name": "知乎",     "profile": P_MAIN,
     "url": "https://zhuanlan.zhihu.com/write",
     "sel": 'textarea[placeholder*="请输入标题"]'},
    {"key": "cto51",   "name": "51CTO",    "profile": P_MAIN,
     "url": "https://blog.51cto.com/blogger/publish?old=1&newBloger=2", "sel": None},
    {"key": "aliyun",  "name": "阿里云",   "profile": P_MAIN,
     "url": "https://developer.aliyun.com/article/new",
     "sel": "#title", "login_marker": "account.aliyun.com/login"},
    {"key": "jianshu", "name": "简书",     "profile": P_MAIN,
     "url": "https://www.jianshu.com/writer#/notebooks/56827897/notes/146913758",
     "sel": "textarea#arthur-editor", "login_marker": "signin"},
    {"key": "xingqiu", "name": "知识星球", "profile": P_MAIN,
     "url": "https://wx.zsxq.com/article?groupId=51114241218584",
     "sel": ".ql-editor", "login_marker": "/login"},
    {"key": "csdn",    "name": "CSDN",     "profile": P_MAIN,
     "url": "https://mp.csdn.net/mp_blog/creation/editor", "sel": None,
     "cookie_logged": ("UserName", "UserToken")},
    {"key": "wechat",  "name": "微信公众号", "profile": P_WECHAT,
     "url": "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77&createType=0&lang=zh_CN",
     "sel": None, "login_markers": ("bizlogin", "loginpage", "startlogin", "/cgi-bin/login", "action=login")},
    {"key": "github",  "name": "GitHub Wiki", "profile": P_GITHUB,
     "url": "https://github.com/LuBu0505/My-Code/wiki/_new", "sel": None,
     "cookie_logged_github": True},
]

PROFILES = {
    P_MAIN:   str(ROOT / "browser_data"),
    P_WECHAT: str(ROOT / "browser_data_wechat"),
    P_GITHUB: str(ROOT / "browser_data_github"),
}


def detect(page, ctx, p):
    """返回 (logged_in: bool, detail: dict)"""
    url = page.url or ""
    detail = {"url": url}
    key = p["key"]
    if key == "github":
        cookies = ctx.cookies()
        gh = [c for c in cookies if "github.com" in (c.get("domain") or "")]
        val = {c["name"]: c["value"] for c in gh}
        logged = val.get("logged_in") == "yes" or bool(val.get("user_session"))
        detail["logged_in_cookie"] = val.get("logged_in", "")
        detail["user_session"] = bool(val.get("user_session"))
    elif key == "csdn":
        names = {c.get("name") for c in ctx.cookies()}
        logged = any(n in names for n in p["cookie_logged"])
        detail["has_user_cookie"] = logged
    elif key == "wechat":
        on_login = any(m in url for m in p["login_markers"])
        body = ""
        try:
            body = (page.locator("body").inner_text())[:800]
        except Exception:
            pass
        login_text = any(k in body for k in
                         ("扫码登录", "微信扫一扫", "扫描二维码登录", "登录微信公众平台",
                          "请重新登录", "请重新登陆"))
        logged = (not on_login) and (not login_text) and "mp.weixin.qq.com" in url
        detail["on_login"] = on_login or login_text
        detail["body_head"] = body[:120]
    elif key == "cto51":
        body = ""
        try:
            body = (page.locator("body").inner_text())[:800]
        except Exception:
            pass
        logged = ("blog.51cto.com" in url) and ("login" not in url.lower()) \
                 and not ("微信扫码登录" in body and "发布" not in body)
        detail["body_head"] = body[:120]
    else:
        marker = p.get("login_marker", "")
        on_login = (marker and marker in url)
        has_sel = False
        if p.get("sel"):
            try:
                has_sel = page.locator(p["sel"]).count() > 0
            except Exception:
                has_sel = False
        logged = (not on_login) and has_sel
        detail["on_login_url"] = bool(on_login)
        detail["has_editor"] = has_sel
    return logged, detail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "outputs" / "auth_check8"))
    ap.add_argument("--wait-login", type=int, default=900,
                    help="集中等待人工登录的最长秒数")
    ap.add_argument("--only", default="", help="只检查指定平台（逗号分隔 key）")
    args = ap.parse_args()

    only = set(x.strip() for x in args.only.split(",") if x.strip())
    targets = [p for p in PLATFORMS if (not only or p["key"] in only)]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "platforms": []}

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        # 每个 profile 组一个 persistent context
        ctxs, pages = {}, {}
        for grp, prof in PROFILES.items():
            ctxs[grp] = pw.chromium.launch_persistent_context(
                prof, headless=False, channel="chrome",
                args=["--disable-blink-features=AutomationControlled"])
        # 逐个平台导航检测
        for p in targets:
            key = p["key"]
            grp = p["profile"]
            ctx = ctxs[grp]
            print(f"\n=== 检查 {p['name']} (profile={grp}) ===", flush=True)
            pg = ctx.pages[0] if (ctx.pages and len(ctxs[grp].pages) == 1
                                  and not any(k in pages for k in pages)) else ctx.new_page()
            # 对主组第一个平台复用初始页，其余新建页，避免互相干扰
            if key in pages:
                pg = pages[key]
            else:
                pg = ctx.new_page() if pages else (ctx.pages[0] if ctx.pages else ctx.new_page())
            pages[key] = pg
            try:
                pg.goto(p["url"], wait_until="domcontentloaded", timeout=90000)
                pg.wait_for_timeout(5000)
                logged, detail = detect(pg, ctx, p)
            except Exception as e:
                logged, detail = False, {"error": str(e)[:200]}
            try:
                pg.screenshot(path=str(out / f"{key}.png"), full_page=False)
            except Exception:
                pass
            report["platforms"].append({"key": key, "name": p["name"],
                                        "profile": grp, "logged_in": logged, **detail})
            print(f"  登录态: {'已登录 OK' if logged else '未登录 / 需要认证'}", flush=True)
            print(f"  当前URL: {detail.get('url', '')[:110]}", flush=True)

        need = [x for x in report["platforms"] if not x["logged_in"]]
        print("\n" + "=" * 68, flush=True)
        print("登录态汇总：", flush=True)
        for x in report["platforms"]:
            print(f"  {'[OK]' if x['logged_in'] else '[需登录]'} {x['name']}", flush=True)
        (out / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        if not need:
            print("\n全部平台已登录，可直接发布。", flush=True)
            for c in ctxs.values():
                c.close()
            return 0

        print(f"\n>>> 需要认证的平台：{', '.join(x['name'] for x in need)}", flush=True)
        print(">>> 相关浏览器窗口已打开，请在对应窗口/标签页手动登录。", flush=True)
        print(f">>> 脚本逐个检测，最长等待 {args.wait_login} 秒，全部成功后自动关闭。", flush=True)
        deadline = time.time() + args.wait_login
        while time.time() < deadline:
            for x in need:
                p = next(pp for pp in targets if pp["key"] == x["key"])
                pg, ctx = pages[x["key"]], ctxs[p["profile"]]
                try:
                    logged, _ = detect(pg, ctx, p)
                except Exception:
                    logged = False
                if logged and not x.get("_done"):
                    x["_done"] = True
                    x["logged_in"] = True
                    print(f"  [登录成功] {x['name']}", flush=True)
            remaining = [x for x in need if not x.get("_done")]
            if not remaining:
                print("\n全部需要认证的平台均已登录完成！", flush=True)
                (out / "report.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                time.sleep(1)
                for c in ctxs.values():
                    c.close()
                return 0
            try:
                pages[remaining[0]["key"]].bring_to_front()
            except Exception:
                pass
            time.sleep(5)

        print("\n[等待超时] 以下平台仍未登录：" +
              ", ".join(x["name"] for x in need if not x.get("_done")), flush=True)
        (out / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        for c in ctxs.values():
            c.close()
        return 2


if __name__ == "__main__":
    sys.exit(main())
