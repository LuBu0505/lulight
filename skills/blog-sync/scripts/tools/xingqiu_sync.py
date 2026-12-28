"""博客园 → 知识星球文章发布器（v1）。

复用本机 Playwright 持久化 profile 的登录态；未登录时打开可见浏览器并展示二维码，
等待人工扫码后自动继续。正文走知识星球「富文本」编辑器：把博客园 HTML 清洗后
通过 paste 事件（text/html）粘贴进 Quill 编辑器，保留标题/代码块/链接/列表。

用法:
    python tools/xingqiu_sync.py <博客园URL>                     # 发布
    python tools/xingqiu_sync.py <URL> --fill-only               # 只填写+截图，不发布
    python tools/xingqiu_sync.py <URL> --title "自定义标题"      # 覆盖抓取标题
    python tools/xingqiu_sync.py <URL> --writer <写作页URL>      # 覆盖默认写作页
    python tools/xingqiu_sync.py <URL> --force                   # 忽略已发布账本
    python tools/xingqiu_sync.py <URL> --no-upload               # 跳过外链图转存（调试）

环境变量:
    XINGQIU_PROFILE  覆盖 browser_data 目录（profile 被占用时用副本）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from bs4 import BeautifulSoup  # noqa: E402

from _blogsync_input import canonical_for  # noqa: E402
from fetch_cnblogs import article_id, extract_body, extract_title, fetch, sanitize  # noqa: E402

WRITER_URL = "https://wx.zsxq.com/article?groupId=51114241218584"
TITLE_SEL = 'input[placeholder="请在这里输入标题"]'
EDITOR_SEL = ".ql-editor"
IMAGE_BTN_SEL = "button.ql-image"
PUBLISH_SEL = ".post.btn"
SAVE_SEL = ".save.btn"
TITLE_LIMIT = 60
BODY_LIMIT = 100000


# --------------------------------------------------------------------------
# 文本 / HTML 处理
# --------------------------------------------------------------------------
def fit_title(title: str, limit: int = TITLE_LIMIT) -> str:
    """知识星球标题框 60 字上限：超长时按语义边界回退，避免半个括号/半个词。"""
    title = (title or "").strip()
    if len(title) <= limit:
        return title
    cut = title[:limit]
    for open_ch, close_ch in (("(", ")"), ("（", "）"), ("【", "】"),
                              ("《", "》"), ("[", "]"), ("「", "」")):
        idx = cut.rfind(open_ch)
        if idx != -1 and cut.find(close_ch, idx) == -1:
            cut = cut[:idx]
            break
    else:
        marks = list(re.finditer(r"[\s,，。:：;；、)）】》]", cut))
        if marks and 0 < len(cut) - marks[-1].end() < 24:
            cut = cut[:marks[-1].end()]
    return cut.rstrip(" ,，:：;；、(（").strip() or title[:limit]


def normalize_html(body_html: str, base_url: str = "") -> str:
    """把清洗后的博客园 HTML 调整为知识星球 Quill 编辑器更友好的形态。"""
    soup = BeautifulSoup(body_html, "html.parser")

    # 博客园 lazyload 图片 common in canonical article.json：data-src/data-original → src
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        # 博客园代码块折叠装饰 GIF（OutliningIndicators，约 80B），非正文配图
        if not src or src.startswith("data:") or "OutliningIndicators" in src:
            img.decompose()
            continue
        if base_url:
            src = urljoin(base_url, src)
        img["src"] = src
        for attr in ("data-src", "data-original", "loading", "class"):
            img.attrs.pop(attr, None)

    # 代码块语言标注：Quill 读取 <pre class="language-xxx">
    for pre in soup.find_all("pre"):
        code = pre.find("code")
        if not code:
            continue
        lang = ""
        for cls in (code.get("class") or []) + (pre.get("class") or []):
            m = re.search(r"language-([\w+#-]+)", cls)
            if m:
                lang = m.group(1)
                break
        for tag in (pre, code):
            tag["class"] = [c for c in (tag.get("class") or []) if not c.startswith("language-")]
        if lang:
            pre["class"] = (pre.get("class") or []) + [f"language-{lang}"]

    # Quill 无 table 模块：拆开表格，保留单元格内部段落/列表，避免整表变纯文本
    for table in soup.find_all("table"):
        blocks: list = []
        for tr in table.find_all("tr"):
            cells = tr.find_all(["td", "th"], recursive=False)
            contents = []
            for cell in cells:
                inner = "".join(str(c) for c in cell.contents)
                if inner.strip():
                    contents.append(f"<p>{inner.strip()}</p>")
                else:
                    contents.append("")
            if contents:
                blocks.append("".join(contents))
        replacement = BeautifulSoup("".join(blocks), "html.parser")
        table.replace_with(replacement)

    # 去掉空段落与 &nbsp; 噪声
    for p in soup.find_all("p"):
        if not p.get_text(strip=True).replace("\xa0", "") and not p.find(["img", "br"]):
            p.decompose()

    return str(soup)


def html_to_text(body_html: str) -> str:
    soup = BeautifulSoup(body_html, "html.parser")
    return soup.get_text(" ", strip=True)


def img_urls(body_html: str) -> list[str]:
    urls: list[str] = []
    soup = BeautifulSoup(body_html, "html.parser")
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        if src.startswith("http") and src not in urls:
            urls.append(src)
    return urls


def download_images(urls: list[str], assets_dir: Path) -> dict[str, Path]:
    """带博客园 Referer 下载外链图，返回 url -> 本地路径。"""
    import requests

    assets_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[str, Path] = {}
    for i, url in enumerate(urls, 1):
        try:
            resp = requests.get(
                url,
                headers={"Referer": "https://www.cnblogs.com/", "User-Agent": "Mozilla/5.0"},
                timeout=40,
            )
            if resp.status_code != 200 or len(resp.content) < 200:
                print(f"  [图片下载失败] {url} status={resp.status_code} size={len(resp.content)}", flush=True)
                continue
            suffix = ".gif" if "gif" in resp.headers.get("Content-Type", "") else ".png"
            path = assets_dir / f"img{i}{suffix}"
            path.write_bytes(resp.content)
            mapping[url] = path
            print(f"  [图片下载] img{i}: {len(resp.content)} bytes", flush=True)
        except Exception as exc:
            print(f"  [图片下载异常] {url}: {exc}", flush=True)
    return mapping


def editor_html(page) -> str:
    return page.evaluate(
        """(sel) => { const el = document.querySelector(sel); return el ? el.innerHTML : ''; }""",
        EDITOR_SEL,
    )


def new_img_urls(before: str, after: str) -> list[str]:
    old = set(re.findall(r'<img[^>]+src="([^"]+)"', before, flags=re.I))
    return [u for u in re.findall(r'<img[^>]+src="([^"]+)"', after, flags=re.I) if u not in old]


def upload_images(page, local_paths: list[Path]) -> tuple[list[str], list[str]]:
    """通过工具栏图片按钮上传本地图，返回 (图床URL列表, 错误列表)。

    失败项在 URL 列表中保留空字符串以维持与原图一一对应；绝不回退 base64
    （base64 发布后会被替换成 disableDownload 占位图）。触发 403/429 时限流退避重试。
    """
    uploaded: list[str] = []
    errors: list[str] = []
    bad_responses: list[str] = []

    def _on_response(resp):
        if resp.status >= 400:
            bad_responses.append(f"{resp.status} {resp.url[:160]}")

    page.on("response", _on_response)
    try:
        for path in local_paths:
            found = ""
            attempt_errors: list[str] = []
            for attempt in range(1, 4):
                before = editor_html(page)
                bad_responses.clear()
                try:
                    with page.expect_file_chooser(timeout=10000) as fc:
                        page.locator(IMAGE_BTN_SEL).click(timeout=5000)
                    fc.value.set_files(str(path))
                except Exception as exc:
                    attempt_errors.append(f"chooser:{str(exc)[:120]}")
                else:
                    for _ in range(25):
                        page.wait_for_timeout(1000)
                        added = new_img_urls(before, editor_html(page))
                        for u in added:
                            if u.startswith("https://article-images.zsxq.com/") or (
                                u.startswith("http") and "cnblogs.com" not in u
                            ):
                                found = u
                                break
                        if found:
                            break
                    if not found:
                        attempt_errors.append(
                            "timeout" + (f"({';'.join(bad_responses[-3:])})" if bad_responses else "")
                        )
                if found:
                    break
                print(f"  [图片上传第{attempt}次未成功] {path.name}: {attempt_errors[-1]}", flush=True)
                if attempt < 3:
                    delay = 8 * attempt
                    print(f"  [限流退避] 等待 {delay}s 后重试...", flush=True)
                    page.wait_for_timeout(delay * 1000)
            if found:
                uploaded.append(found)
                print(f"  [图片上传成功] {path.name} -> {found[:100]}", flush=True)
            else:
                uploaded.append("")
                msg = f"{path.name}: {' | '.join(attempt_errors)}"
                errors.append(msg)
                print(f"  [图片上传最终失败] {msg}", flush=True)
            page.wait_for_timeout(400)
    finally:
        page.remove_listener("response", _on_response)
    return uploaded, errors


def replace_img_urls(body_html: str, originals: list[str], uploaded: list[str]) -> str:
    for src, dst in zip(originals, uploaded):
        if dst:
            body_html = body_html.replace(f'src="{src}"', f'src="{dst}"')
    return body_html


# --------------------------------------------------------------------------
# 页面交互
# --------------------------------------------------------------------------
def prepare_qr(page) -> bool:
    """登录页自动勾选协议并展开二维码，返回是否处于登录页。"""
    if "/login" not in page.url:
        return False
    try:
        if page.locator(".protocol").count() > 0:
            page.locator(".protocol").first.click(timeout=5000)
            page.wait_for_timeout(500)
        qr = page.locator(".get-qr-btn")
        if qr.count() > 0:
            qr.first.click(timeout=5000)
            page.wait_for_timeout(3000)
    except Exception as exc:
        print(f"  [二维码展开失败] {exc}", flush=True)
    return True


def wait_login(page, seconds: int, out: Path) -> bool:
    if page.locator(EDITOR_SEL).count() > 0 and "/login" not in page.url:
        return True
    if seconds <= 0:
        return False
    on_login = prepare_qr(page)
    if on_login:
        page.screenshot(path=str(out / "login_qr.png"), full_page=True)
        print("NOT_LOGGED_IN：请在浏览器窗口中使用知识星球 App 扫码登录。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后自动继续。", flush=True)
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            state = page.evaluate(
                """(sel) => ({url: location.href, editor: !!document.querySelector(sel)})""",
                EDITOR_SEL,
            )
            if "zsxq.com" in state["url"] and "/login" not in state["url"] and state["editor"]:
                print(f"LOGIN_OK after {waited}s", flush=True)
                page.wait_for_timeout(3000)
                return True
        except Exception:
            pass
        if waited % 15 == 0:
            print(f"  等待登录中... {waited}/{seconds}s", flush=True)
    return False


def native_set_input(page, selector: str, value: str) -> bool:
    return page.evaluate(
        """([sel, val]) => {
            const el = document.querySelector(sel);
            if (!el) return false;
            const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
            setter.call(el, val);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new Event('blur', { bubbles: true }));
            return true;
        }""",
        [selector, value],
    )


def clear_editor(page) -> None:
    """彻底清空 Quill 编辑器：用 Range 全选 + execCommand('delete')，可同时删除文本与图片 blot。"""
    page.locator(EDITOR_SEL).click(timeout=10000)
    page.evaluate(
        """(sel) => {
            const el = document.querySelector(sel);
            if (!el) return;
            el.focus();
            const r = document.createRange();
            r.selectNodeContents(el);
            const s = window.getSelection();
            s.removeAllRanges();
            s.addRange(r);
            document.execCommand('delete');
        }""",
        EDITOR_SEL,
    )
    page.wait_for_timeout(500)
    # 兜底：若仍有残留图片 blot，逐个点选删除
    for _ in range(200):
        imgs = page.locator(f"{EDITOR_SEL} img")
        if imgs.count() == 0:
            break
        try:
            imgs.first.click(timeout=5000)
            page.keyboard.press("Delete")
            page.wait_for_timeout(300)
        except Exception:
            break


def paste_html(page, body_html: str) -> None:
    """清空 Quill 编辑器后以 text/html 粘贴事件写入，保留富文本结构。"""
    clear_editor(page)
    page.evaluate(
        """([sel, html]) => {
            const el = document.querySelector(sel);
            if (!el) throw new Error('editor not found');
            el.focus();
            const doc = new DOMParser().parseFromString(html, 'text/html');
            const plain = doc.body.textContent || '';
            const dt = new DataTransfer();
            dt.setData('text/html', html);
            dt.setData('text/plain', plain);
            el.dispatchEvent(new ClipboardEvent('paste', {
                bubbles: true, cancelable: true, clipboardData: dt
            }));
        }""",
        [EDITOR_SEL, body_html],
    )
    page.wait_for_timeout(2500)


def read_state(page) -> dict:
    return page.evaluate(
        """([titleSel, editorSel]) => {
            const t = document.querySelector(titleSel);
            const e = document.querySelector(editorSel);
            return {
                url: location.href,
                title: t ? t.value : null,
                titleCount: (document.body.innerText.match(/标题字数：[^\\n]+/) || [''])[0],
                bodyCount: (document.body.innerText.match(/正文字数：[^\\n]+/) || [''])[0],
                editorTextLen: e ? (e.textContent || '').length : 0,
                editorHead: e ? (e.innerText || '').slice(0, 160) : '',
                images: e ? e.querySelectorAll('img').length : 0,
                publishVisible: !!document.querySelector('.post.btn'),
            };
        }""",
        [TITLE_SEL, EDITOR_SEL],
    )


def handle_dialogs(page) -> list[str]:
    """处理发布后的确认弹窗，返回动作列表。"""
    actions: list[str] = []
    for _ in range(8):
        page.wait_for_timeout(1000)
        candidates = page.locator("div.confirm, .dialog, .modal")
        if candidates.count() == 0:
            break
        text = candidates.first.inner_text()
        clicked = False
        for label in ("确认发布", "确定发布", "确认", "确定", "发布"):
            btn = page.get_by_text(label, exact=True)
            if btn.count() > 0 and btn.last.is_visible():
                try:
                    btn.last.click(timeout=3000)
                    actions.append(f"clicked:{label}")
                    clicked = True
                    break
                except Exception:
                    pass
        if not clicked:
            actions.append(f"unhandled:{text[:60]}")
            break
    return actions


def wait_published(page, timeout: int = 60) -> tuple[bool, str]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        page.wait_for_timeout(1500)
        try:
            url = page.url
            text = page.evaluate("() => document.body.innerText || ''")
            # 成功页是 articles.zsxq.com/id_xxx.html，编辑器是 wx.zsxq.com/article
            if "articles.zsxq.com/id_" in url or "wx.zsxq.com/topic/" in url:
                return True, url
            if "发布成功" in text or "发表成功" in text:
                return True, url
        except Exception:
            pass
    return False, page.url


def open_article_for_edit(page, article_url: str, title: str) -> None:
    """从写作页进入「我的文章 → 已发布」，找到目标文章并点「修改」。"""
    page.get_by_text("我的文章", exact=True).first.click(timeout=8000)
    page.wait_for_timeout(800)
    page.get_by_text("已发布", exact=True).first.click(timeout=8000)
    page.wait_for_timeout(3000)

    items = page.locator(".item")
    key = title[:36]
    candidates = []
    for i in range(items.count()):
        item = items.nth(i)
        try:
            if (title in item.inner_text()) or (article_url and article_url in item.inner_html()) or (
                len(title) >= 24 and key in item.inner_text()
            ):
                candidates.append(item)
        except Exception:
            continue
    if not candidates:
        raise RuntimeError(f"未在「已发布」列表中找到文章: {title[:40]}")

    target = candidates[0]
    target.hover(timeout=8000)
    target.locator(".edit").filter(has_text="修改").first.click(timeout=8000)
    page.wait_for_timeout(1500)
    if page.locator(".confirm").count() > 0 and page.locator(".confirm").first.is_visible():
        page.locator(".confirm").filter(has_text="确定").first.click(timeout=8000)
        page.wait_for_timeout(5000)

    actual = page.locator(TITLE_SEL).input_value()
    if actual != title:
        raise RuntimeError(f"修改模式载入的标题不匹配（候选 {len(candidates)} 个）: {actual[:60]!r} != {title[:60]!r}")
    print("EDIT_MODE: 已载入待修改文章", flush=True)


def ensure_column(page, writer_url: str, article_url: str, column_name: str) -> dict:
    """把文章收录到指定专栏；已收录则保持。返回处理状态。"""
    if not column_name:
        return {"skipped": True}
    query = parse_qs(urlparse(writer_url).query)
    group_id = (query.get("groupId") or [""])[0]
    if not group_id:
        raise RuntimeError(f"写作页 URL 缺少 groupId: {writer_url}")
    page.goto(f"https://wx.zsxq.com/group/{group_id}", wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(7000)

    topic = page.locator(f'app-topic:has(a[href="{article_url}"])')
    if topic.count() == 0:
        raise RuntimeError(f"星球首页未找到文章主题: {article_url}")
    topic.first.locator(".column").first.click(timeout=8000)
    page.wait_for_timeout(1500)

    item = page.locator(".list-item").filter(has_text=column_name).first
    if item.count() == 0:
        raise RuntimeError(f"未找到专栏: {column_name}")
    cls = item.get_attribute("class") or ""
    collected = "已收录" in item.inner_text() or "selected" in cls
    if not collected:
        item.click(timeout=5000)
        page.wait_for_timeout(600)
    page.locator(".confirm.btn").click(timeout=8000)
    page.wait_for_timeout(2500)
    status = "already_collected" if collected else "added"
    print(f"COLUMN: {column_name} ({status})", flush=True)
    return {"column": column_name, "status": status}


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def prepare(url: str, title_override: str | None, out_root: Path) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body_html = canon["body_html"]
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = sanitize(extract_body(page_html), url)

    fitted = fit_title(title)
    if fitted != title.strip():
        print(f"  [标题] 超出知识星球 60 字上限，语义截断为 {len(fitted)} 字: {fitted}", flush=True)

    body_html = normalize_html(body_html, url)
    expected_text = html_to_text(body_html)
    if len(expected_text) > BODY_LIMIT:
        raise RuntimeError(f"正文 {len(expected_text)} 字超出知识星球 {BODY_LIMIT} 字上限")

    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article.html").write_text(body_html, encoding="utf-8")
    (out / "source.json").write_text(
        json.dumps({
            "title": title, "title_used": fitted, "source": url,
            "writer_url": WRITER_URL, "chars": len(expected_text),
            "images": len(img_urls(body_html)),
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "aid": aid, "title": title, "title_used": fitted,
        "body_html": body_html, "expected_len": len(expected_text), "out": out,
    }


def load_ledger(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取到的标题")
    ap.add_argument("--writer", default=WRITER_URL, help="知识星球写作页 URL")
    ap.add_argument("--fill-only", action="store_true", help="只填写并截图，不保存不发布")
    ap.add_argument("--update", help="修改已发布文章（传文章 URL，如 https://articles.zsxq.com/id_xxx.html）")
    ap.add_argument("--column", default="Azure 知识专栏",
                    help="发布后收录到专栏（默认 Azure 知识专栏；传空字符串跳过）")
    ap.add_argument("--force", action="store_true", help="已发布文章仍重新发布")
    ap.add_argument("--no-upload", action="store_true", help="跳过外链图转存（调试用）")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--profile", default=os.environ.get("XINGQIU_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "xingqiu"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, Path(args.out))
    out: Path = data["out"]
    print(f"TITLE: {data['title_used']} ({len(data['title_used'])} chars)", flush=True)
    print(f"BODY: {data['expected_len']} chars, images={len(img_urls(data['body_html']))}", flush=True)

    ledger_path = Path(args.out).resolve() / "published.json"
    ledger = load_ledger(ledger_path)
    if not args.force and not args.fill_only and not args.update and data["aid"] in ledger:
        print(f"SKIP: 文章 {data['aid']} 已在账本中（{ledger[data['aid']].get('url', '')}），使用 --force 强制重发。", flush=True)
        return 0

    profile = args.profile or str(ROOT / "browser_data")
    report: dict = {
        "source": args.url, "title": data["title"], "title_used": data["title_used"],
        "writer_url": args.writer, "profile": profile,
        "mode": "update" if args.update else ("fill-only" if args.fill_only else "publish"),
        "update_url": args.update or "", "column": args.column,
    }

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile, headless=False,
            locale="zh-CN", viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        messages: list[str] = []
        page.on("console", lambda m: messages.append(f"{m.type}: {m.text[:300]}") if m.type == "error" else None)
        try:
            page.goto(args.writer, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(6000)

            if not wait_login(page, args.login_wait, out):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成，终止。", flush=True)
                return 2

            page.screenshot(path=str(out / "01_editor.png"), full_page=True)

            if args.update:
                open_article_for_edit(page, args.update, data["title_used"])

            body_html = data["body_html"]
            originals = img_urls(body_html)
            uploaded_urls: list[str] = []
            if originals and not args.no_upload:
                mapping = download_images(originals, out / "assets")
                local_paths = [mapping[u] for u in originals if u in mapping]
                uploaded_urls, upload_errors = upload_images(page, local_paths)
                # 若部分原图未下载成功，补齐空位保证与原图顺序一致
                if len(uploaded_urls) < len(originals):
                    uploaded_urls += [""] * (len(originals) - len(uploaded_urls))
                body_html = replace_img_urls(body_html, originals, uploaded_urls)
                ok_count = sum(1 for u in uploaded_urls if u)
                report["image_upload"] = {
                    "downloaded": len(mapping), "uploaded": ok_count,
                    "failed": len(originals) - ok_count,
                    "urls": [u for u in uploaded_urls if u],
                    "errors": upload_errors,
                }
                (out / "article.html").write_text(body_html, encoding="utf-8")
                if report["image_upload"]["failed"] > 0:
                    report["status"] = "image_failed"
                    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                    print(f"STATUS: image_failed (下载={len(mapping)}, 上传成功={ok_count}, 失败={report['image_upload']['failed']})，未发布以避免产生坏图文章。", flush=True)
                    return 7
            else:
                report["image_upload"] = {"skipped": True, "count": len(originals)}

            # 上传图片可能往编辑器追加内容，粘贴前统一清空
            native_set_input(page, TITLE_SEL, data["title_used"])
            page.wait_for_timeout(300)
            paste_html(page, body_html)

            state = read_state(page)
            report["before_publish"] = state
            page.screenshot(path=str(out / "02_filled.png"), full_page=True)
            print(f"STATE: title={state['title']!r} editorTextLen={state['editorTextLen']} "
                  f"images={state['images']} bodyCount={state['bodyCount']!r}", flush=True)

            if state["title"] != data["title_used"]:
                report["status"] = "title_mismatch"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 标题读回不一致，终止。", flush=True)
                return 3
            if state["editorTextLen"] < data["expected_len"] * 0.65:
                report["status"] = "body_too_short"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FAIL: 正文校验未通过（{state['editorTextLen']} < {int(data['expected_len'] * 0.65)}），终止。", flush=True)
                return 4

            if args.fill_only:
                report["status"] = "filled"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FILL_ONLY: 已填写并截图，未发布。", flush=True)
                return 0

            page.locator(PUBLISH_SEL).click(timeout=10000)
            page.wait_for_timeout(1500)
            report["dialog_actions"] = handle_dialogs(page)
            page.screenshot(path=str(out / "03_after_publish_click.png"), full_page=True)

            if args.update:
                final_url = args.update
                page.goto(final_url, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(5000)
                valid_urls = [u for u in uploaded_urls if u]
                img_check = page.evaluate(
                    """() => {
                        const c = document.documentElement.outerHTML;
                        const imgs = [...document.querySelectorAll('img')].filter(i => {
                            const s = i.getAttribute('src') || '';
                            return s.includes('article-images.zsxq.com')
                                && !!(i.offsetWidth || i.offsetHeight || i.getClientRects().length);
                        });
                        return {visible: imgs.length, placeholder: c.includes('disableDownload')};
                    }"""
                )
                ok = (not img_check["placeholder"]) and img_check["visible"] >= len(valid_urls)
                report["image_verify"] = {"expected": len(valid_urls), **img_check}
            else:
                ok, final_url = wait_published(page)

            report["final_url"] = final_url
            report["status"] = "published" if ok else "unknown"
            report["console_errors"] = messages[:20]
            page.screenshot(path=str(out / "04_final.png"), full_page=True)

            if ok:
                if args.column:
                    report["column_result"] = ensure_column(page, args.writer, final_url, args.column)
                entry = {
                    "title": data["title_used"], "url": final_url,
                    "source": args.url, "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                if args.update and data["aid"] in ledger:
                    entry["published_at"] = ledger[data["aid"]].get("published_at", entry["published_at"])
                    entry["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                ledger[data["aid"]] = entry
                ledger_path.parent.mkdir(parents=True, exist_ok=True)
                ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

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
