"""博客园 → CSDN 文章发布器。

实现要点（2026-12-08 实测，CSDN 创作中心新版写作页）：
- 正文是 CKEditor 4 富文本，位于 `iframe.cke_wysiwyg_frame`，外层文档没有 contenteditable
- 通过 ClipboardEvent 粘贴 `text/html` 写入正文；CSDN 在此过程中把外链图自动转存到
  `i-blog.csdnimg.cn`（走 bizapi.csdn.net 的外部图片存储接口），博客园防盗链不再是问题
- 标题是 `textarea#txtTitle`（不是 input），maxlength=100，最少 5 字
- 文章标签为必填项，CSDN 会按正文自动推荐 3 个（azure / java / microsoft 之类），
  默认沿用推荐标签；需要覆盖时用 --tags
- 摘要 `textarea[placeholder^="摘要"]`，256 字上限，不填则平台自动截取正文前 256 字

用法:
    python tools/csdn_sync.py <博客园URL>                  # 发布
    python tools/csdn_sync.py <URL> --fill-only            # 只填写+截图，不保存不发布
    python tools/csdn_sync.py <URL> --draft                # 保存草稿
    python tools/csdn_sync.py <URL> --title "自定义标题"
    python tools/csdn_sync.py <URL> --tags "Azure Service Bus,SNAT" --summary "自定义摘要"
    python tools/csdn_sync.py <URL> --login-wait 900       # 等待人工登录秒数

环境变量:
    CSDN_PROFILE  覆盖 browser_data 目录（profile 被占用时用副本）
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from csdn_clean import clean  # noqa: E402
from fetch_cnblogs import article_id, extract_body, extract_title, fetch, sanitize  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

EDITOR_URL = "https://mp.csdn.net/mp_blog/creation/editor"
LOGIN_URL = "https://passport.csdn.net/login"
TITLE_SEL = "#txtTitle"
SUMMARY_SEL = 'textarea[placeholder^="摘要"]'
FRAME_SEL = "iframe.cke_wysiwyg_frame"
PUBLISH_TEXT = "发布博客"
DRAFT_TEXT = "保存草稿"
TAG_BTN = "button.tag__btn-tag.active"
TAG_INPUT = 'input[placeholder*="Enter键入可添加自定义标签"]'

# 发布/草稿成功后的落地页特征
SUCCESS_URL_HINTS = ("/article/details/", "/creation/success", "blog.csdn.net")


def make_summary(text: str, limit: int = 250) -> str:
    """从正文纯文本生成摘要（CSDN 上限 256 字）。"""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("。", "；", "，", "！", "？"):
        idx = cut.rfind(sep)
        if idx > limit * 0.6:
            return cut[: idx + 1]
    return cut


def prepare(url: str, title_override: str | None, summary_override: str | None,
            out_root: Path) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body_html = canon["body_html"]
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = sanitize(extract_body(page_html), url)
    editor_html, stats = clean(body_html)
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", editor_html))
    summary = summary_override or make_summary(text)

    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article.html").write_text(editor_html, encoding="utf-8")
    (out / "source.json").write_text(json.dumps({
        "title": title, "source": url, "summary": summary, "stats": stats,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"aid": aid, "title": title, "html": editor_html, "summary": summary,
            "stats": stats, "text": text, "out": out}


# ---------------------------------------------------------------- 浏览器动作

def logged_in(ctx) -> bool:
    names = {c.get("name") for c in ctx.cookies()}
    return "UserName" in names or "UserToken" in names


def wait_login(ctx, page, seconds: int) -> bool:
    if logged_in(ctx):
        return True
    if seconds <= 0:
        return False
    print("NOT_LOGGED_IN：请在弹出的浏览器窗口中登录 CSDN（扫码或账号密码）。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后脚本自动继续。", flush=True)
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


def snapshot(page, out: Path, name: str) -> None:
    try:
        page.screenshot(path=str(out / name), full_page=False)
    except Exception as exc:
        print(f"  screenshot failed: {exc}")


def set_title(page, title: str) -> bool:
    loc = page.locator(TITLE_SEL)
    if loc.count() == 0:
        return False
    loc.first.click()
    loc.first.fill(title, timeout=10000)
    page.wait_for_timeout(300)
    if loc.first.input_value() != title:
        page.evaluate(
            """([sel, val]) => {
                const el = document.querySelector(sel);
                const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
                setter.call(el, val);
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
            }""",
            [TITLE_SEL, title],
        )
    return page.locator(TITLE_SEL).first.input_value() == title


PASTE_JS = r"""(html) => {
    const frame = document.querySelector('iframe.cke_wysiwyg_frame');
    if (!frame) return 'no_frame';
    const doc = frame.contentDocument;
    const body = doc.body;
    body.focus();
    // 清空旧内容（草稿恢复 / 重复运行时避免叠加）：
    // 不能用 body.innerHTML='' 或 setData('')，会破坏 CKEditor editable 结构导致粘贴失效；
    // 用选区 + execCommand('delete') 走编辑器自己的命令通道。
    try {
        const sel = doc.getSelection();
        sel.removeAllRanges();
        const range = doc.createRange();
        range.selectNodeContents(body);
        sel.addRange(range);
        doc.execCommand('delete', false, null);
    } catch (e) {}
    // 清空后必须把光标放回正文，否则 CKEditor 认为没有插入点会丢弃 paste
    try {
        const sel = doc.getSelection();
        sel.removeAllRanges();
        const caret = doc.createRange();
        caret.setStart(body, 0);
        caret.collapse(true);
        sel.addRange(caret);
    } catch (e) {}
    body.focus();
    const dt = new DataTransfer();
    dt.setData('text/html', html);
    dt.setData('text/plain', html.replace(/<[^>]+>/g, ''));
    body.dispatchEvent(new ClipboardEvent('paste', {
        clipboardData: dt, bubbles: true, cancelable: true,
    }));
    return 'pasted';
}"""


def editor_state(page) -> dict:
    return page.evaluate(
        r"""() => {
            const f = document.querySelector('iframe.cke_wysiwyg_frame');
            if (!f || !f.contentDocument) return {ok: false};
            const doc = f.contentDocument;
            const imgs = Array.from(doc.querySelectorAll('img'))
                .map(im => (im.getAttribute('src') || ''))
                .filter(s => s && !s.startsWith('data:'));
            return {
                ok: true,
                textLen: (doc.body.innerText || '').length,
                h2: doc.querySelectorAll('h2').length,
                h3: doc.querySelectorAll('h3').length,
                pre: doc.querySelectorAll('pre').length,
                table: doc.querySelectorAll('table').length,
                img: imgs.length,
                imgSrc: imgs.map(s => s.slice(0, 80)),
                counter: (document.body.innerText.match(/共\s*\d+\s*字/) || [''])[0],
            };
        }"""
    )


def wait_images(page, expect: int, timeout_s: int = 60) -> dict:
    """等待 CSDN 把外链图转存到自己的图床。"""
    waited = 0
    last = {}
    while waited < timeout_s:
        last = editor_state(page)
        srcs = last.get("imgSrc") or []
        if expect == 0 or (len(srcs) >= expect and all("csdnimg.cn" in s for s in srcs)):
            return last
        page.wait_for_timeout(2000)
        waited += 2
        if waited % 10 == 0:
            print(f"  等待图片转存... {waited}s ({len(srcs)}/{expect})", flush=True)
    return last


def set_summary(page, text: str) -> bool:
    loc = page.locator(SUMMARY_SEL)
    if loc.count() == 0:
        return False
    loc.first.click()
    loc.first.fill(text, timeout=10000)
    page.wait_for_timeout(300)
    return loc.first.input_value().strip() == text.strip()


def tag_state(page) -> dict:
    return page.evaluate(
        r"""() => {
            const pick = (sel) => Array.from(document.querySelectorAll(sel))
                .map(el => (el.innerText || '').trim()).filter(Boolean);
            // 找到「文章标签」所在的表单项，dump 其结构以便定位已选标签胶囊
            let area = null;
            const items = Array.from(document.querySelectorAll('.el_mcm-form-item, [class*="form-item"]'));
            for (const it of items) {
                if ((it.innerText || '').includes('文章标签')) { area = it; break; }
            }
            return {
                chips: pick('.el_mcm-tag').slice(0, 12),
                selected: area ? Array.from(area.querySelectorAll('[class*="tag"]'))
                    .map(el => ({cls: String(el.className).slice(0, 60), text: (el.innerText || '').trim().slice(0, 20)}))
                    .filter(t => t.text).slice(0, 10) : [],
                selectedNames: area ? Array.from(area.querySelectorAll('.el_mcm-tag.is-closable'))
                    .map(el => (el.innerText || '').trim()) : [],
                areaHtml: area ? area.innerHTML.slice(0, 1200) : null,
                checked: document.querySelectorAll('.tag__option-chk:checked').length,
            };
        }"""
    )


def add_tags(page, tags: list[str]) -> list[str]:
    added: list[str] = []
    btn = page.locator(TAG_BTN)
    if btn.count() == 0:
        return added
    btn.first.click()
    page.wait_for_timeout(1500)
    inp = page.locator(TAG_INPUT)
    if inp.count() == 0:
        return added
    for tag in tags:
        try:
            inp.first.click()
            inp.first.fill(tag)
            page.wait_for_timeout(1500)
            hit = page.locator(
                f'[class*="option"]:has-text("{tag}"), li:has-text("{tag}")'
            ).filter(visible=True)
            clicked = False
            for i in range(min(hit.count(), 6)):
                try:
                    if hit.nth(i).is_visible():
                        hit.nth(i).click(timeout=3000)
                        clicked = True
                        break
                except Exception:
                    continue
            if not clicked:
                inp.first.press("Enter")
            added.append(tag)
            page.wait_for_timeout(1200)
        except Exception as exc:
            print(f"  tag failed {tag}: {exc}", flush=True)
    # 关闭标签弹窗（X / Escape）
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        close = page.locator(".el_mcm-dialog__headerbtn, .el_mcm-dialog__close, [class*='dialog'] [class*='close']")
        if close.count() > 0 and close.first.is_visible():
            close.first.click(timeout=3000)
            page.wait_for_timeout(600)
    except Exception:
        pass
    return added


def click_button(page, text: str) -> bool:
    loc = page.get_by_role("button", name=text, exact=True)
    if loc.count() == 0:
        loc = page.locator("button, div[role='button'], a").filter(has_text=text)
    for i in range(loc.count()):
        try:
            el = loc.nth(i)
            if el.is_visible():
                el.click(timeout=6000)
                return True
        except Exception:
            continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取到的标题")
    ap.add_argument("--summary", help="覆盖自动生成的摘要（≤256 字）")
    ap.add_argument("--tags", default="", help="逗号分隔的文章标签，默认沿用 CSDN 自动推荐")
    ap.add_argument("--fill-only", action="store_true", help="只填写并截图，不保存不发布")
    ap.add_argument("--draft", action="store_true", help="保存草稿而不是发布")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--profile", default=os.environ.get("CSDN_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "csdn"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, args.summary, Path(args.out))
    out: Path = data["out"]
    stats = data["stats"]
    print(f"TITLE: {data['title']}")
    print(f"TITLE_LEN: {len(data['title'])}")
    print(f"STATS: {stats}")
    print(f"EDITOR_HTML: {len(data['html'])} chars | TEXT: {stats['text_chars']} chars")

    profile = args.profile or str(ROOT / "browser_data")
    mode = "fill-only" if args.fill_only else ("draft" if args.draft else "publish")
    report: dict = {
        "source": args.url, "title": data["title"], "summary": data["summary"],
        "stats": stats, "profile": profile, "mode": mode,
    }
    tags = [t.strip() for t in args.tags.split(",") if t.strip()]

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile,
            headless=False,
            locale="zh-CN",
            viewport={"width": 1600, "height": 1000},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text[:200]}") if m.type == "error" else None)
        try:
            page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)

            if not wait_login(ctx, page, args.login_wait):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成，终止。", flush=True)
                return 2

            page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=90000)
            # 等编辑器 iframe 就绪
            try:
                page.wait_for_selector(FRAME_SEL, timeout=40000)
            except Exception:
                report["status"] = "editor_not_ready"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 编辑器 iframe 未加载，页面结构可能已改版。", flush=True)
                return 3
            page.wait_for_timeout(4000)
            snapshot(page, out, "01_editor.png")

            # ---- 标题 ----
            if not set_title(page, data["title"]):
                report["status"] = "title_fill_failed"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 标题未能写入 #txtTitle", flush=True)
                return 4

            # ---- 正文 ----
            res = page.evaluate(PASTE_JS, data["html"])
            print(f"PASTE: {res}", flush=True)
            page.wait_for_timeout(3000)
            state = wait_images(page, stats["images"], timeout_s=75)
            report["after_paste"] = state
            print(f"EDITOR: {json.dumps(state, ensure_ascii=False)[:400]}", flush=True)

            # ---- 摘要 ----
            summary_ok = set_summary(page, data["summary"])
            report["summary_filled"] = summary_ok
            print(f"SUMMARY: {summary_ok} ({len(data['summary'])} chars)", flush=True)

            # ---- 标签 ----
            before_tags = tag_state(page)
            report["tags_before"] = before_tags
            if tags:
                added = add_tags(page, tags)
                report["tags_added"] = added
            report["tags_after"] = tag_state(page)
            print(f"TAGS: before={before_tags} after={report['tags_after']}", flush=True)

            page.wait_for_timeout(1500)
            snapshot(page, out, "02_filled.png")

            # ---- 校验闸门 ----
            text_ratio = state.get("textLen", 0) / max(1, stats["text_chars"])
            report["text_ratio"] = round(text_ratio, 3)
            report["checks"] = {
                "title_match": page.locator(TITLE_SEL).first.input_value() == data["title"],
                "text_ratio": round(text_ratio, 3),
                "h2_ok": state.get("h2", 0) >= 1,
                "pre_ok": state.get("pre", 0) >= stats["code_blocks"],
                "table_ok": state.get("table", 0) >= stats["tables"],
                "img_ok": state.get("img", 0) >= stats["images"],
            }
            print("CHECKS:", report["checks"], flush=True)
            if not report["checks"]["title_match"] or text_ratio < 0.8:
                report["status"] = "fill_gate_failed"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 填写校验未通过，不执行发布。", flush=True)
                return 5

            if args.fill_only:
                report["status"] = "fill_only"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FILL_ONLY: 已完成填写，未保存未发布。", flush=True)
                return 0

            # ---- 保存草稿 / 发布 ----
            target = DRAFT_TEXT if args.draft else PUBLISH_TEXT
            if not click_button(page, target):
                report["status"] = f"button_not_found_{target}"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FAIL: 未找到按钮「{target}」", flush=True)
                return 6
            print(f"CLICKED: {target}", flush=True)

            observed: list[dict] = []
            success = False
            for i in range(30):
                page.wait_for_timeout(2000)
                try:
                    url = page.url
                    texts = page.evaluate(
                        r"""() => {
                            const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
                            return {
                                buttons: Array.from(document.querySelectorAll('button, [role=button], a'))
                                    .filter(vis).map(el => (el.innerText || '').trim())
                                    .filter(t => /^(确认|确定|继续发布|仍要发布|发布|取消|我知道了)$/.test(t)).slice(0, 10),
                                body: (document.body.innerText || '').slice(0, 3000),
                                checkboxes: Array.from(document.querySelectorAll('input[type=checkbox]'))
                                    .map(el => ({checked: el.checked, label: (el.closest('label') || el.parentElement || {}).innerText || ''}))
                                    .filter(c => /同意|声明|原创/.test(c.label)).slice(0, 5),
                            };
                        }"""
                    )
                    observed.append({"url": url, "buttons": texts["buttons"]})
                    for cb in texts["checkboxes"]:
                        if not cb["checked"]:
                            page.evaluate(
                                """() => {
                                    const boxes = Array.from(document.querySelectorAll('input[type=checkbox]'));
                                    const el = boxes.find(b => /同意|声明|原创/.test((b.closest('label')||b.parentElement||{}).innerText||''));
                                    if (el && !el.checked) el.click();
                                }"""
                            )
                    for confirm in ("确认", "确定", "继续发布", "仍要发布", "我知道了"):
                        if confirm in texts["buttons"]:
                            click_button(page, confirm)
                            print(f"  confirm clicked: {confirm}", flush=True)
                            break

                    body = texts["body"]
                    if "/article/details/" in url or "发布成功" in body or "保存成功" in body or "草稿保存成功" in body:
                        success = True
                        if "/article/details/" in url:
                            break
                except Exception:
                    pass

            report["after"] = {"url": page.url, "observed": observed[-6:]}
            report["console_errors"] = errors[:8]
            snapshot(page, out, "03_after_click.png")

            body_text = ""
            try:
                body_text = page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
            except Exception:
                pass
            words = [w for w in ("发布成功", "保存成功", "草稿保存成功", "审核", "提交成功") if w in body_text]
            report["success_words"] = words

            if success or "/article/details/" in page.url:
                report["status"] = "draft" if args.draft else "published"
                if "/article/details/" in page.url:
                    report["article_url"] = page.url.split("?")[0]
                else:
                    # 发布成功页不跳文章页，从「查看文章」链接取公开地址
                    try:
                        link = page.evaluate(
                            r"""() => {
                                const a = Array.from(document.querySelectorAll('a'))
                                    .map(x => x.href || '')
                                    .find(h => /blog\.csdn\.net\/[^/]+\/article\/details\/\d+/.test(h));
                                return a ? a.split('?')[0] : null;
                            }"""
                        )
                        if link:
                            report["article_url"] = link
                    except Exception:
                        pass
                # 幂等账本
                ledger = Path(args.out) / "published.json"
                try:
                    book = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
                except Exception:
                    book = {}
                book[args.url] = {
                    "title": data["title"], "url": report.get("article_url", page.url),
                    "at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                }
                ledger.write_text(json.dumps(book, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                report["status"] = "submitted_unverified"

            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("FINAL_URL:", page.url, flush=True)
            print("STATUS:", report["status"], "| WORDS:", words, flush=True)
            print("REPORT:", out / "report.json", flush=True)
        finally:
            ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
