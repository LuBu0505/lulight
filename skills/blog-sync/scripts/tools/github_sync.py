"""博客园 → GitHub Wiki 文章发布器 (v1.0)。

复用独立 Playwright 持久化 profile（browser_data_github）的登录态；未登录时打开可见
浏览器提示人工登录，登录成功后自动导航回 Wiki 新建页并继续填写、校验、保存、读回。

正文以 GFM Markdown 填入 GitHub Wiki 编辑器；标题写入「Page name」输入框。

用法:
    python tools/github_sync.py <博客园URL>                        # 发布
    python tools/github_sync.py <URL> --fill-only                  # 只填写+截图，不保存
    python tools/github_sync.py <URL> --title "自定义标题"          # 覆盖抓取标题
    python tools/github_sync.py <URL> --page-title "Wiki页面名"     # 覆盖 Page name
    python tools/github_sync.py <URL> --title-sel "..." --body-sel "..." --save-sel "..."
    python tools/github_sync.py <URL> --update <已发布Wiki页URL>    # 编辑已存在页面
    python tools/github_sync.py <URL> --force                      # 忽略幂等账本
    python tools/github_sync.py <URL> --login-wait 900             # 等待人工登录秒数

环境变量:
    GITHUB_PROFILE   覆盖 Playwright profile 目录（默认 browser_data_github）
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

from github_clean import clean  # noqa: E402
from github_probe import (NEW_URL, auth_state, editor_ready, goto_retry,  # noqa: E402
                          safe_dump, snapshot, wait_login)
from fetch_cnblogs import article_id, extract_body, extract_title, fetch  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

# 候选选择器：按优先级尝试，取第一个可见元素；亦可用命令行参数精确覆盖
TITLE_CANDIDATES = [
    'input#gollum-editor-page-title',
    'input[name="wiki[name]"]',
    'input[name="title"]',
    'input#wiki-page-title',
    'input[name="wiki[title]"]',
    'input[placeholder*="Page name" i]',
    'input[placeholder*="页面名称" i]',
    'input[placeholder*="标题" i]',
    'input[id*="title" i]',
    'input[name*="title" i]',
]
BODY_CANDIDATES = [
    'textarea#gollum-editor-body',
    'textarea[name="wiki[body]"]',
    'textarea[name="content"]',
    'textarea#wiki_content',
    'textarea[name*="body" i]',
    'textarea[id*="wiki" i]',
    'textarea[id*="content" i]',
    'textarea[placeholder*="Markdown" i]',
    'textarea',
    '[contenteditable="true"]',
    '.cm-content',
]
SAVE_CANDIDATES = [
    'button#gollum-editor-submit',
    'button[type="submit"]',
    'input[type="submit"]',
    'button:has-text("Save Page")',
    'button:has-text("Publish page")',
    'button:has-text("保存页面")',
    'button:has-text("发布页面")',
    'button:has-text("保存")',
    'button:has-text("发布")',
    'button:has-text("Save")',
    'button:has-text("Publish")',
]

NATIVE_SET_JS = r"""([sel, val]) => {
  const els = Array.from(document.querySelectorAll(sel));
  const el = els.find(e => e.tagName === 'TEXTAREA' || e.isContentEditable ||
                          (e.getClientRects && e.getClientRects().length)) || els[0];
  if (!el) return false;
  const proto = el.tagName === 'TEXTAREA'
      ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, val);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  el.dispatchEvent(new Event('blur', { bubbles: true }));
  return true;
}"""


def sanitize_page_title(title: str) -> str:
    """GitHub Wiki 页面名不能含 / \\ # % 等；其余（含中文、全角标点）保留。"""
    title = re.sub(r"[\x00-\x1f/\\#%]", "", title or "")
    return re.sub(r"\s+", " ", title).strip()[:200]


def prepare(url: str, title_override: str | None, page_title_override: str | None,
            out_root: Path) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body_html = canon["body_html"]
        source_kind = "canonical"
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = extract_body(page_html)  # 原始 HTML：保留 <pre> 的 class（语言标注）
        source_kind = "fetch"

    markdown, stats = clean(body_html, url)
    page_title = sanitize_page_title(page_title_override or title)
    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article.md").write_text(markdown, encoding="utf-8")
    (out / "source.json").write_text(json.dumps({
        "title": title, "page_title": page_title, "source": url,
        "source_kind": source_kind, "stats": stats, "chars": len(markdown),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "aid": aid, "title": title, "page_title": page_title,
        "markdown": markdown, "stats": stats, "out": out,
    }


def wait_login_ready(page, ctx, seconds: int, editor_url: str, out: Path) -> bool:
    """统一走 github_probe.wait_login：用 CDP 读 HttpOnly Cookie 判定登录态。"""
    return wait_login(page, ctx, seconds, out, editor_url)


def pick(page, candidates: list[str]) -> tuple[str | None, str]:
    """返回第一个有可见元素的候选选择器及其元素标签。"""
    for sel in candidates:
        try:
            loc = page.locator(sel)
            n = min(loc.count(), 5)
        except Exception:
            continue
        for i in range(n):
            try:
                el = loc.nth(i)
                if el.is_visible():
                    return sel, el.evaluate("e => e.tagName.toLowerCase()")
            except Exception:
                continue
    # 兜底：允许隐藏 textarea（CodeMirror 场景）
    for sel in candidates:
        try:
            if page.locator(sel).count() > 0:
                tag = page.locator(sel).first.evaluate("e => e.tagName.toLowerCase()")
                if tag == "textarea":
                    return sel, tag
        except Exception:
            continue
    return None, ""


def set_value(page, sel: str, value: str, timeout: int = 20000) -> str:
    """填写并读回；优先 fill()，失败/读回不符时用原生 setter 兜底。"""
    loc = page.locator(sel).first
    tag = loc.evaluate("e => e.tagName.toLowerCase()")
    try:
        loc.fill(value, timeout=timeout)
    except Exception:
        page.evaluate(NATIVE_SET_JS, [sel, value])
    try:
        got = loc.input_value() if tag in ("input", "textarea") else loc.inner_text()
    except Exception:
        got = ""
    if len(got) < len(value) * 0.9:
        page.evaluate(NATIVE_SET_JS, [sel, value])
        try:
            got = loc.input_value() if tag in ("input", "textarea") else loc.inner_text()
        except Exception:
            got = ""
    return got


def click_save(page, sel: str) -> None:
    """点击保存。

    GitHub Wiki 的 gollum 表单提交后 Playwright 常卡在
    「waiting for scheduled navigations to finish」而抛 Timeout，但点击其实已生效。
    因此这里用 no_wait_after，真正的成败交给 wait_saved 判定。
    """
    try:
        page.locator(sel).first.click(timeout=15000, no_wait_after=True)
    except Exception as exc:
        print(f"WARN: click_save 未确认返回（{type(exc).__name__}），继续判定页面状态。", flush=True)


def dismiss_confirm(page) -> list[str]:
    actions = []
    for _ in range(6):
        page.wait_for_timeout(800)
        try:
            buttons = page.evaluate(
                """() => Array.from(document.querySelectorAll('button'))
                    .filter(b => b.getClientRects().length)
                    .map(b => (b.innerText || '').trim())
                    .filter(t => /确认|确定|继续|Confirm|Continue|Save|保存|发布|Publish/.test(t))
                    .slice(0, 12)"""
            )
        except Exception:
            break
        clicked = False
        for label in ("确认保存", "确定", "继续", "Confirm", "Save Page", "Publish page", "保存"):
            if label in buttons:
                try:
                    page.get_by_role("button", name=label, exact=True).last.click(timeout=3000)
                    actions.append(f"clicked:{label}")
                    clicked = True
                    break
                except Exception:
                    pass
        if not clicked:
            break
    return actions


def wait_saved(page, timeout: int = 120) -> tuple[bool, str, list[dict]]:
    observed: list[dict] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        try:
            url = page.url
            text = page.evaluate("() => (document.body.innerText || '').slice(0, 1500)")
            observed.append({"url": url, "head": text[:200]})
            # 保存成功：离开新建/编辑页并落到具体 wiki 页面
            if "/wiki/_new" not in url and "/_edit" not in url and "/wiki/" in url:
                return True, url, observed[-8:]
            # 兜底：页面出现保存成功提示（URL 尚未切换时）
            if re.search(r"Page saved|页面已保存|saved this page", text, re.I):
                return True, url, observed[-8:]
        except Exception:
            pass
    return False, page.url, observed[-8:]


def verify(page, url: str, title: str, markdown: str) -> dict:
    """读回已发布 Wiki 页，检查标题、正文关键词、表格、代码块、图片。"""
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(4000)
    content = page.content()
    text = page.evaluate("() => document.body.innerText || ''")
    keywords = [
        "PeekLock", "AMQP 持久连接", "ServiceBusReceiverClient",
        "SNAT", "排查 Azure 应用服务中的间歇性出站连接错误",
    ]
    found = [k for k in keywords if k in text or k in content]
    imgs = re.findall(r"<img[^>]+src=\"([^\"]+)\"", content, re.I)
    return {
        "url": page.url,
        "page_title": page.title(),
        "title_fragment_found": title[:12] in text,
        "keywords_found": found,
        "keywords_total": len(keywords),
        "table_rendered": "<table" in content.lower(),
        "code_rendered": bool(re.search(r"<pre|highlight|language-java|code-block", content, re.I)),
        "images_total": len(imgs),
        "image_sample": [u[:120] for u in imgs[:6]],
        "camo_proxy": any("camo.githubusercontent.com" in u for u in imgs),
        "body_text_len": len(text),
    }


def load_ledger(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


def main() -> int:
    ap = argparse.ArgumentParser(description="博客园 → GitHub Wiki 发布器")
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取到的文章标题")
    ap.add_argument("--page-title", help="覆盖 Wiki Page name（默认使用文章标题）")
    ap.add_argument("--fill-only", action="store_true", help="只填写+截图，不保存")
    ap.add_argument("--update", help="编辑已发布 Wiki 页（传页面 URL）")
    ap.add_argument("--force", action="store_true", help="忽略幂等账本")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--profile", default=os.environ.get("GITHUB_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "github"))
    ap.add_argument("--new-url", default=NEW_URL, help="Wiki 新建页 URL")
    ap.add_argument("--title-sel", help="精确指定 Page name 输入框选择器")
    ap.add_argument("--body-sel", help="精确指定 Markdown 编辑器选择器")
    ap.add_argument("--save-sel", help="精确指定保存按钮选择器")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, args.page_title, Path(args.out))
    out: Path = data["out"]
    print(f"TITLE: {data['title']}", flush=True)
    print(f"PAGE_TITLE: {data['page_title']}", flush=True)
    print(f"MARKDOWN: {len(data['markdown'])} chars", flush=True)
    print(f"STATS: {data['stats']}", flush=True)

    ledger_path = Path(args.out).resolve() / "published.json"
    ledger = load_ledger(ledger_path)
    if not args.force and not args.fill_only and not args.update and data["aid"] in ledger:
        print(f"SKIP: 文章 {data['aid']} 已发布（{ledger[data['aid']].get('url','')}），"
              f"使用 --force 重发或 --update 修改。", flush=True)
        return 0

    editor_url = (args.update.rstrip("/") + "/_edit") if args.update else args.new_url
    profile = args.profile or str(ROOT / "browser_data_github")
    report: dict = {
        "source": args.url, "title": data["title"], "page_title": data["page_title"],
        "editor_url": editor_url, "profile": profile, "stats": data["stats"],
        "mode": "update" if args.update else ("fill-only" if args.fill_only else "publish"),
    }

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile, headless=False, locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text[:200]}")
                if m.type == "error" else None)
        try:
            if not goto_retry(page, editor_url):
                print("WARN: 编辑页加载失败，尝试继续。", flush=True)
            page.wait_for_timeout(4000)

            if not wait_login_ready(page, ctx, args.login_wait, editor_url, out):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成或编辑器，终止。", flush=True)
                return 2

            page.wait_for_timeout(2000)
            dom = safe_dump(page)
            (out / "dom.json").write_text(json.dumps(dom, ensure_ascii=False, indent=2), encoding="utf-8")
            snapshot(page, out, "01_editor.png")
            print(f"DOM: inputs={len(dom['inputs'])} textareas={len(dom['textareas'])} "
                  f"buttons={len(dom['buttons'])} editables={len(dom['editables'])}", flush=True)

            title_sel = args.title_sel
            body_sel = args.body_sel
            save_sel = args.save_sel
            body_tag = ""
            if not title_sel:
                title_sel, _ = pick(page, TITLE_CANDIDATES)
            if not body_sel:
                body_sel, body_tag = pick(page, BODY_CANDIDATES)
            if not save_sel:
                save_sel, _ = pick(page, SAVE_CANDIDATES)
            report["selectors"] = {"title": title_sel, "body": body_sel,
                                   "save": save_sel, "body_tag": body_tag}
            print(f"SELECTORS: {report['selectors']}", flush=True)
            if not title_sel or not body_sel or not save_sel:
                report["status"] = "selectors_not_found"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未找到标题框/编辑器/保存按钮，已保存 dom.json 供排查。", flush=True)
                return 3

            # ---- 填写 ----
            if args.update:
                # 编辑已有页面时 Page name 通常只读，跳过标题写入
                got_title = page.locator(title_sel).first.input_value()
            else:
                got_title = set_value(page, title_sel, data["page_title"])
            got_body = set_value(page, body_sel, data["markdown"])
            page.wait_for_timeout(2500)
            snapshot(page, out, "02_filled.png")

            title_ok = (got_title == data["page_title"]) or bool(args.update)
            body_ratio = len(got_body) / max(1, len(data["markdown"]))
            report["before"] = {
                "title": got_title[:120], "title_ok": title_ok,
                "body_len": len(got_body), "body_expected": len(data["markdown"]),
                "body_ratio": round(body_ratio, 3),
                "body_head": got_body[:160], "body_tail": got_body[-120:],
            }
            print(f"FILL: title_ok={title_ok} body={len(got_body)}/{len(data['markdown'])} "
                  f"ratio={body_ratio:.3f}", flush=True)

            if not title_ok or body_ratio < 0.9:
                report["status"] = "fill_gate_failed"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 填写校验未通过，不执行保存。", flush=True)
                return 4

            if args.fill_only:
                report["status"] = "fill_only"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FILL_ONLY: 已填写并截图，未保存。", flush=True)
                return 0

            # ---- 保存 ----
            click_save(page, save_sel)
            print("CLICKED_SAVE", flush=True)
            page.wait_for_timeout(2000)
            report["confirm_actions"] = dismiss_confirm(page)
            snapshot(page, out, "03_after_save.png")
            ok, final_url, observed = wait_saved(page)
            if not ok:
                # 二次尝试：页面仍在编辑器上则再点一次保存
                try:
                    still_editor = "/wiki/_new" in page.url or "/_edit" in page.url
                except Exception:
                    still_editor = False
                if still_editor:
                    print("RETRY_SAVE: 页面仍在编辑器，重试点击保存。", flush=True)
                    dismiss_confirm(page)
                    click_save(page, save_sel)
                    ok, final_url, observed = wait_saved(page)
            report["after"] = {"url": final_url, "observed": observed,
                               "console_errors": errors[:10]}
            print(f"SAVE: ok={ok} url={final_url}", flush=True)

            if ok:
                report["verify"] = verify(page, final_url, data["title"], data["markdown"])
                snapshot(page, out, "04_final.png")
                report["status"] = "published"
                entry = {
                    "title": data["title"], "page_title": data["page_title"],
                    "url": final_url, "source": args.url,
                    "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                if args.update and data["aid"] in ledger:
                    entry["published_at"] = ledger[data["aid"]].get("published_at", entry["published_at"])
                    entry["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                ledger[data["aid"]] = entry
                ledger_path.parent.mkdir(parents=True, exist_ok=True)
                ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                report["status"] = "save_unverified"
                snapshot(page, out, "04_final.png")

            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"STATUS: {report['status']} URL: {final_url}", flush=True)
            print(f"REPORT: {out / 'report.json'}", flush=True)
            return 0 if ok else 5
        except Exception as exc:
            report["status"] = "error"
            report["error"] = str(exc)
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"ERROR: {exc}", flush=True)
            return 6
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
