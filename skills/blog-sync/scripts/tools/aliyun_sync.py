"""博客园 → 阿里云开发者社区文章发布器。

复用本机 Playwright 持久化 profile 的登录态；未登录时打开可见浏览器等待人工登录，
登录后自动继续。正文以 Markdown 填入阿里云写作页（左侧输入、右侧预览）。

用法:
    python tools/aliyun_sync.py <博客园URL>                 # 发布
    python tools/aliyun_sync.py <URL> --fill-only           # 只填写+截图，不保存不发布
    python tools/aliyun_sync.py <URL> --draft               # 存为草稿
    python tools/aliyun_sync.py <URL> --title "自定义标题"   # 覆盖标题
    python tools/aliyun_sync.py <URL> --login-wait 900      # 等待人工登录秒数

环境变量:
    ALIYUN_PROFILE  覆盖 browser_data 目录（profile 被占用时用副本）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from aliyun_clean import clean  # noqa: E402
from fetch_cnblogs import article_id, extract_body, extract_title, fetch  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

EDITOR_URL = (
    "https://developer.aliyun.com/article/new?spm="
    "a2c6h.13046898.sub-nav-developer-custom.d_custom_3.4efb6ffaENfzwj#/"
)
TITLE_SEL = "#title"
BODY_SEL = "textarea.textarea"
ABSTRACT_SEL = "#abstractContent"
PUBLISH_TEXT = "发布文章"
DRAFT_TEXT = "存为草稿"


def make_abstract(markdown: str, limit: int = 200) -> str:
    """从正文第一段生成摘要（阿里云发布时摘要必填，上限 300 字）。"""
    lines = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "```", "|", "---", "- ", "* ")):
            continue
        if line.startswith(">"):
            line = line.lstrip("> ").strip()
        lines.append(line)
        if len("".join(lines)) >= limit:
            break
    text = "".join(lines)
    # 只清理 Markdown 强调符；保留 [] 这类原文标点（如 Request.QueryString["Title"]）
    text = re.sub(r"[*_`]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        for sep in ("。", "；", "，", " "):
            idx = cut.rfind(sep)
            if idx > limit * 0.5:
                cut = cut[:idx + (1 if sep != " " else 0)]
                break
        text = cut
    return text[:limit]


def prepare(url: str, title_override: str | None, out_root: Path,
            abstract_override: str | None = None) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body_html = canon["body_html"]
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = extract_body(page_html)
    markdown, stats = clean(body_html)
    abstract = abstract_override or make_abstract(markdown)

    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article.md").write_text(markdown, encoding="utf-8")
    (out / "source.json").write_text(json.dumps({
        "title": title, "source": url, "abstract": abstract, "stats": stats,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"aid": aid, "title": title, "markdown": markdown,
            "abstract": abstract, "stats": stats, "out": out}


def native_set(page, selector: str, value: str) -> bool:
    """用原生 setter 绕过 React/Vue 的受控组件值绑定。"""
    return page.evaluate(
        """([sel, val]) => {
            const el = document.querySelector(sel);
            if (!el) return false;
            const proto = el.tagName === 'TEXTAREA'
                ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
            setter.call(el, val);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new Event('blur', { bubbles: true }));
            return true;
        }""",
        [selector, value],
    )


def wait_login(page, seconds: int) -> bool:
    if "account.aliyun.com/login" not in page.url and page.locator(TITLE_SEL).count() > 0:
        return True
    if seconds <= 0:
        return False
    print("NOT_LOGGED_IN：请在弹出的浏览器窗口中登录阿里云开发者社区。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后脚本自动继续。", flush=True)
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            state = page.evaluate(
                """(sel) => ({
                    url: location.href,
                    hasTitle: !!document.querySelector(sel),
                })""",
                TITLE_SEL,
            )
            if "account.aliyun.com/login" not in state["url"] and state["hasTitle"]:
                print(f"LOGIN_OK after {waited}s", flush=True)
                return True
        except Exception:
            pass
        if waited % 15 == 0:
            print(f"  等待登录... {waited}/{seconds}s", flush=True)
    return False


def click_by_text(page, text: str, exact: bool = False) -> bool:
    loc = page.get_by_role("button", name=text, exact=exact)
    if loc.count() == 0:
        loc = page.locator("button, a").filter(has_text=text)
    if loc.count() == 0:
        return False
    for i in range(loc.count()):
        el = loc.nth(i)
        try:
            if el.is_visible():
                el.click(timeout=5000)
                return True
        except Exception:
            continue
    return False


def snapshot(page, out: Path, name: str) -> Path:
    path = out / name
    try:
        page.screenshot(path=str(path), full_page=True)
    except Exception as exc:
        print(f"  screenshot failed: {exc}")
    return path


def read_editor_state(page) -> dict:
    return page.evaluate(
        """([titleSel, bodySel, absSel]) => {
            const t = document.querySelector(titleSel);
            const b = document.querySelector(bodySel);
            const a = document.querySelector(absSel);
            return {
                url: location.href,
                title: t ? t.value : null,
                bodyLen: b ? b.value.length : 0,
                bodyHead: b ? b.value.slice(0, 160) : '',
                bodyTail: b ? b.value.slice(-120) : '',
                abstractLen: a ? a.value.length : 0,
                buttons: Array.from(document.querySelectorAll('button')).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }).map(el => (el.innerText || '').trim()).filter(Boolean).slice(0, 20),
            };
        }""",
        [TITLE_SEL, BODY_SEL, ABSTRACT_SEL],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取到的标题")
    ap.add_argument("--abstract", help="覆盖自动生成的摘要（≤300 字）")
    ap.add_argument("--fill-only", action="store_true", help="只填写并截图，不保存不发布")
    ap.add_argument("--draft", action="store_true", help="存为草稿而不是发布")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--profile", default=os.environ.get("ALIYUN_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "aliyun"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, Path(args.out), args.abstract)
    out: Path = data["out"]
    print(f"TITLE: {data['title']}")
    print(f"TITLE_LEN: {len(data['title'])}")
    print(f"STATS: {data['stats']}")
    print(f"MARKDOWN: {len(data['markdown'])} chars")

    profile = args.profile or str(ROOT / "browser_data")
    report: dict = {
        "source": args.url, "title": data["title"], "abstract": data["abstract"],
        "stats": data["stats"], "profile": profile,
        "mode": "fill-only" if args.fill_only else ("draft" if args.draft else "publish"),
    }

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text[:300]}") if m.type == "error" else None)
        # 阿里云「存为草稿」是静默保存：不跳转、无成功提示词。
        # 用保存接口的实际网络响应判定，避免误报 submitted_unverified。
        api_responses: list[dict] = []

        def _on_response(resp):
            try:
                url = resp.url
                if not any(k in url.lower() for k in ("draft", "article", "save", "content", "blog")):
                    return
                if resp.request.method not in ("POST", "PUT", "PATCH"):
                    return
                body = ""
                try:
                    body = resp.text()[:600]
                except Exception:
                    pass
                api_responses.append({"url": url, "status": resp.status, "body": body})
            except Exception:
                pass

        page.on("response", _on_response)
        try:
            page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(4000)

            if not wait_login(page, args.login_wait):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成，终止。", flush=True)
                return 2

            page.wait_for_timeout(2000)
            snapshot(page, out, "01_editor.png")

            # ---- 标题 ----
            title_el = page.locator(TITLE_SEL)
            if title_el.count() == 0:
                raise RuntimeError("未找到标题框 #title，页面结构可能已改版")
            title_el.first.fill(data["title"], timeout=10000)
            if title_el.first.input_value() != data["title"]:
                native_set(page, TITLE_SEL, data["title"])
            page.wait_for_timeout(500)

            # ---- 正文 ----
            body_loc = page.locator(BODY_SEL)
            if body_loc.count() == 0:
                raise RuntimeError("未找到正文编辑器 textarea.textarea，页面结构可能已改版")
            body_loc.first.fill(data["markdown"], timeout=20000)
            got = body_loc.first.input_value()
            if len(got) < len(data["markdown"]) * 0.9:
                native_set(page, BODY_SEL, data["markdown"])
                got = body_loc.first.input_value()

            # 摘要：阿里云正文虽未标记 required，但发布时强校验「请输入摘要」
            abs_loc = page.locator(ABSTRACT_SEL)
            if abs_loc.count() > 0:
                abs_loc.first.fill(data["abstract"], timeout=10000)
                if abs_loc.first.input_value() != data["abstract"]:
                    native_set(page, ABSTRACT_SEL, data["abstract"])

            page.wait_for_timeout(3000)

            state = read_editor_state(page)
            report["before"] = state
            report["title_match"] = state["title"] == data["title"]
            report["body_ratio"] = state["bodyLen"] / max(1, len(data["markdown"]))
            snapshot(page, out, "02_filled.png")
            print(f"FILL: title_match={report['title_match']} body={state['bodyLen']}/{len(data['markdown'])} "
                  f"ratio={report['body_ratio']:.3f}", flush=True)
            print("BUTTONS:", state["buttons"], flush=True)

            if not report["title_match"] or report["body_ratio"] < 0.9:
                report["status"] = "fill_gate_failed"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 填写校验未通过，不执行发布。", flush=True)
                return 3

            if args.fill_only:
                report["status"] = "fill_only"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FILL_ONLY: 已完成填写，未保存未发布。", flush=True)
                return 0

            # ---- 保存草稿 / 发布 ----
            target = DRAFT_TEXT if args.draft else PUBLISH_TEXT
            if not click_by_text(page, target, exact=True):
                report["status"] = f"button_not_found_{target}"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FAIL: 未找到按钮 {target}", flush=True)
                return 4
            print(f"CLICKED: {target}", flush=True)

            # 轮询确认弹窗 / 跳转
            # 关键：阿里云可能弹「请完成安全验证」滑块，属于人工介入点。
            # 一旦检测到滑块，停止自动点「确认」，保持浏览器打开，等待用户手动完成。
            observed: list[dict] = []
            final_url = page.url
            captcha_seen = False
            for i in range(24):
                page.wait_for_timeout(2500)
                try:
                    final_url = page.url
                    dialogs = page.evaluate(
                        """() => Array.from(document.querySelectorAll('button'))
                            .filter(el => { const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0; })
                            .map(el => (el.innerText || '').trim())
                            .filter(t => /确定|确认|继续|发布|取消/.test(t)).slice(0, 12)"""
                    )
                    body_now = page.evaluate("() => (document.body.innerText || '')")
                    # 滑块 DOM 特征（阿里云/阿里系常见 nc 验证码组件）
                    slider_dom = page.evaluate(
                        """() => {
                            const sels = ['.nc_scale','.nc_wrapper','.btn_slide','.nc_iconfont',
                                '[class*=captcha]','[class*=nc-]','[class*=slide]'];
                            for (const s of sels) {
                                const el = document.querySelector(s);
                                if (el) { const r = el.getBoundingClientRect();
                                    if (r.width > 0 && r.height > 0) return s; }
                            }
                            return '';
                        }"""
                    )
                    msgs = page.evaluate(
                        """() => Array.from(document.querySelectorAll('[class*=message],[role=alert]'))
                            .map(el => (el.innerText || '').trim()).filter(Boolean).slice(0, 10)"""
                    )
                    observed.append({"url": final_url, "buttons": dialogs, "messages": msgs})
                    # 滑块安全验证检测：停止自动点击，等待人工
                    if ("安全验证" in body_now or "滑动" in body_now
                            or "完成拼图" in body_now or "captcha" in body_now.lower()
                            or slider_dom):
                        if not captcha_seen:
                            captcha_seen = True
                            report["captcha_wait"] = True
                            snapshot(page, out, "03_captcha.png")
                            # 注入醒目横幅：无论用户何时回来，都能一眼看到该做什么
                            try:
                                page.evaluate("""() => {
                                    if (document.getElementById('__blogsync_banner')) return;
                                    const d = document.createElement('div');
                                    d.id = '__blogsync_banner';
                                    d.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;'
                                        + 'background:#d32f2f;color:#fff;font:20px/1.6 sans-serif;'
                                        + 'padding:16px 24px;text-align:center;box-shadow:0 2px 14px rgba(0,0,0,.45)';
                                    d.innerHTML = '⚠️ 需要您手动操作：请在页面下方完成【滑块安全验证】并完成发布。'
                                        + '<br>浏览器窗口会一直保持打开，发布成功后脚本自动继续。';
                                    document.body.appendChild(d);
                                }""")
                            except Exception:
                                pass
                            print("\n[需要人工] 检测到「请完成安全验证」滑块。", flush=True)
                            print("           请在浏览器窗口中手动拖动滑块完成验证，", flush=True)
                            print("           并按提示完成后续发布；脚本会等待并检测成功页。", flush=True)
                            print(f"           最长等待 {args.login_wait} 秒。", flush=True)
                        # 人工完成滑块后通常会跳转，这里只检测跳转，不再点任何确认
                        if ("article/detail" in final_url
                                or "/article/" in re.sub(r"/new.*$", "", final_url)
                                or "success" in final_url or "管理" in page.title()):
                            break
                        continue
                    for confirm in ("确认发布", "确定", "继续发布", "确认"):
                        if confirm in dialogs and confirm != "取消":
                            click_by_text(page, confirm, exact=True)
                            print(f"  confirm clicked: {confirm}", flush=True)
                            break
                    if ("article/detail" in final_url or "/article/" in re.sub(r"/new.*$", "", final_url)
                            or "success" in final_url or "管理" in page.title()):
                        break
                except Exception:
                    pass
                if i == 3:
                    snapshot(page, out, "03_after_click.png")

            # 若检测到滑块，转入人工等待循环：保持浏览器打开，轮询跳转/成功提示
            # 关键：只认 URL 真正跳转到 /article/<数字> 详情页才判成功。
            # 绝不能用 body 里的「审核中/发布成功」等词——编辑器页面本身就有这些字样，会误判！
            def _article_detail(u: str) -> bool:
                return bool(re.search(r"/article/\d+", u)) and "/new" not in u

            if captcha_seen:
                deadline = time.time() + args.login_wait
                while time.time() < deadline:
                    page.wait_for_timeout(3000)
                    try:
                        final_url = page.url
                        if _article_detail(final_url) or "article/detail" in final_url or "success" in final_url:
                            print("  [人工验证完成] 检测到发布成功页:", final_url, flush=True)
                            report["captcha_wait"] = "done"
                            break
                    except Exception:
                        pass
                else:
                    print("  [人工等待超时] 滑块未完成或未检测到发布成功。", flush=True)
                    report["captcha_wait"] = "timeout"

            report["after"] = {"url": page.url, "title": page.title(), "observed": observed[-8:]}
            report["console_errors"] = errors[:10]
            snapshot(page, out, "04_final.png")

            body_text = page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
            success_words = [w for w in ("发布成功", "提交成功", "保存成功", "审核中", "已发布") if w in body_text]
            report["success_words"] = success_words
            report["save_api"] = api_responses[-6:]

            # 判定优先级：
            # 1) 明确的成功提示词 / 详情页 URL → published
            # 2) 存草稿/发布接口（排除 arms 埋点）返回 2xx 且 success:true / code 200 → 成功
            # 3) 其余 → submitted_unverified（保守，不误报成功）
            def _save_succeeded(r: dict) -> bool:
                url = r["url"].lower()
                # 埋点与草稿接口都不能作为「发布成功」依据
                if "arms-retcode" in url or "r.png" in url:
                    return False
                if "articleDraft" in url or "putDraft" in url:
                    return False
                if not (200 <= r["status"] < 300):
                    return False
                body = r["body"].lower().replace(" ", "").replace("\n", "")
                if '"success":false' in body or '"success": false' in body:
                    return False
                return (
                    '"success":true' in body
                    or '"code":"200"' in body
                    or '"code":200' in body
                    or "添加成功" in r["body"]
                    or "保存成功" in r["body"]
                )

            ok_api = [r for r in api_responses if _save_succeeded(r)]
            report["save_api_ok"] = [{"url": r["url"], "status": r["status"]} for r in ok_api]
            # 滑块场景：只有 captcha_wait=done 且 URL 真正跳到详情页才算发布成功。
            # 「审核中」等 body 关键词不可信（编辑器页面自带这些字样）。
            captcha_done = captcha_seen and report.get("captcha_wait") == "done"
            on_detail = _article_detail(page.url) or "detail" in page.url
            if captcha_seen:
                report["status"] = "published" if (captcha_done and on_detail) else "captcha_waiting_or_not_published"
            elif on_detail or success_words:
                report["status"] = "published"
            elif ok_api:
                report["status"] = "draft" if args.draft else "published"
            else:
                report["status"] = "submitted_unverified"
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("FINAL_URL:", page.url, flush=True)
            print("SUCCESS_WORDS:", success_words, flush=True)
            print("REPORT:", out / "report.json", flush=True)
        finally:
            ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
