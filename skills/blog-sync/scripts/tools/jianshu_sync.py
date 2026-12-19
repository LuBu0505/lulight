"""博客园 → 简书文章发布器（v2）。

复用本机 Playwright 持久化 profile 的登录态；未登录时打开可见浏览器等待人工登录，
登录后自动继续。正文以 Markdown 填入简书写作页 textarea#arthur-editor。

v2 关键：简书会尝试把 Markdown 外链图转存到自己的图床，但博客园图片有防盗链，
转存失败会弹「有图片未上传成功」并把图替换成 [图片上传失败...]。
解决：先把博客园图片带 Referer 下载到本地，用简书编辑器的 file input 上传到
upload-images.jianshu.io，拿到简书图床 URL 后再替换 Markdown 里的外链。

用法:
    python tools/jianshu_sync.py <博客园URL>                    # 发布（覆盖当前笔记）
    python tools/jianshu_sync.py <URL> --fill-only             # 只填写+截图，不保存不发布
    python tools/jianshu_sync.py <URL> --title "自定义标题"     # 覆盖抓取标题
    python tools/jianshu_sync.py <URL> --writer <写作页URL>     # 覆盖默认写作页
    python tools/jianshu_sync.py <URL> --login-wait 900        # 等待人工登录秒数

默认写作页：用户指定的已有笔记（notes/146913758），脚本会覆盖其标题与正文。
环境变量:
    JIANSHU_PROFILE  覆盖 browser_data 目录（profile 被占用时用副本）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from jianshu_clean import clean  # noqa: E402
from fetch_cnblogs import article_id, extract_body, extract_title, fetch  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

WRITER_URL = "https://www.jianshu.com/writer#/notebooks/56827897/notes/146913758"
TITLE_SEL = "input._24i7u"
BODY_SEL = "textarea#arthur-editor"
# 新笔记是「发布文章」(publicize)；已发布笔记再编辑是「发布更新」(compile)
PUBLISH_SELS = ['a[data-action="publicize"]', 'a[data-action="compile"]']
PUBLISH_SEL = PUBLISH_SELS[0]
NEW_ARTICLE_SEL = "div._1GsW5"  # 左侧「新建文章」按钮
SAVE_STATE_SEL = "p._3-3KB"
IMAGE_MODAL_SEL = 'a[data-action="openImageModal"]'
UPLOAD_INPUT_SEL = "input#kalamu-upload-image"
IMG_MD_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^\s)]+)\)")


def find_publish_button(page):
    """返回页面上可用的发布按钮（新笔记 publicize / 已发布笔记 compile）。"""
    for sel in PUBLISH_SELS:
        loc = page.locator(sel)
        for i in range(loc.count()):
            try:
                if loc.nth(i).is_visible():
                    return loc.nth(i), sel
            except Exception:
                continue
    return None, None


def start_new_article(page) -> bool:
    """点左侧「新建文章」，创建空白笔记（避免覆盖已发布笔记）。"""
    btn = page.locator(NEW_ARTICLE_SEL)
    if btn.count() == 0:
        return False
    btn.first.click(timeout=10000)
    page.wait_for_timeout(2500)
    return page.locator(BODY_SEL).count() > 0


def download_images(markdown: str, assets_dir: Path) -> dict[str, Path]:
    """把 Markdown 中的外链图下载到本地（带博客园 Referer），返回 url -> 本地路径。"""
    import requests
    assets_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[str, Path] = {}
    urls = []
    for _alt, url in IMG_MD_RE.findall(markdown):
        if url not in urls:
            urls.append(url)
    for i, url in enumerate(urls, 1):
        try:
            resp = requests.get(
                url,
                headers={"Referer": "https://www.cnblogs.com/", "User-Agent": "Mozilla/5.0"},
                timeout=40,
            )
            if resp.status_code != 200 or len(resp.content) < 500:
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


def upload_images(page, local_paths: list[Path]) -> list[str]:
    """用简书图片 modal 的 file input 上传本地图片，返回简书图床 URL 列表。"""
    urls: list[str] = []
    for path in local_paths:
        before = page.locator(BODY_SEL).input_value()
        page.locator(IMAGE_MODAL_SEL).first.click(timeout=8000)
        page.wait_for_timeout(800)
        page.locator(UPLOAD_INPUT_SEL).set_input_files(str(path))
        # 轮询直到正文新增一个 upload-images.jianshu.io 链接
        found = ""
        for _ in range(20):
            page.wait_for_timeout(1000)
            after = page.locator(BODY_SEL).input_value()
            new = re.findall(r"!\[[^\]]*\]\((https://upload-images\.jianshu\.io/[^\s)]+)\)", after)
            old = re.findall(r"!\[[^\]]*\]\((https://upload-images\.jianshu\.io/[^\s)]+)\)", before)
            added = [u for u in new if u not in old]
            if added:
                found = added[-1]
                break
        if found:
            urls.append(found)
            print(f"  [图片上传成功] {path.name} -> {found[:80]}...", flush=True)
        else:
            print(f"  [图片上传失败] {path.name}", flush=True)
        # 关闭可能残留的 modal
        if page.locator('[role="dialog"]').count() > 0:
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
    return urls


def replace_image_urls(markdown: str, original_urls: list[str], uploaded_urls: list[str]) -> str:
    """把 Markdown 里的博客园外链替换为简书图床 URL（按顺序一一对应）。"""
    for src, dst in zip(original_urls, uploaded_urls):
        markdown = markdown.replace(f"]({src})", f"]({dst})")
    return markdown


def prepare(url: str, title_override: str | None, out_root: Path) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body_html = canon["body_html"]
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = extract_body(page_html)
    markdown, stats = clean(body_html)
    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article.md").write_text(markdown, encoding="utf-8")
    (out / "source.json").write_text(json.dumps({
        "title": title, "source": url, "stats": stats, "writer_url": WRITER_URL,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"aid": aid, "title": title, "markdown": markdown, "stats": stats, "out": out}


def native_set(page, selector: str, value: str) -> bool:
    """用原生 setter 绕过 React 受控组件值绑定，并触发 input/change/blur。"""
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
    if page.locator(BODY_SEL).count() > 0:
        return True
    if seconds <= 0:
        return False
    print("NOT_LOGGED_IN：请在弹出的浏览器窗口中登录简书。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后脚本自动继续。", flush=True)
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            if page.evaluate("(sel) => !!document.querySelector(sel)", BODY_SEL):
                print(f"LOGIN_OK after {waited}s", flush=True)
                return True
        except Exception:
            pass
        if waited % 15 == 0:
            print(f"  等待登录... {waited}/{seconds}s", flush=True)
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
        """([titleSel, bodySel, saveSel]) => {
            const t = document.querySelector(titleSel);
            const b = document.querySelector(bodySel);
            const s = document.querySelector(saveSel);
            return {
                url: location.href,
                title: t ? t.value : null,
                bodyLen: b ? b.value.length : 0,
                bodyHead: b ? b.value.slice(0, 140) : '',
                bodyTail: b ? b.value.slice(-120) : '',
                saveState: s ? (s.innerText || '').trim() : null,
                brokenImages: b ? (b.value.match(/图片上传失败/g) || []).length : 0,
                jianshuImages: b ? (b.value.match(/upload-images\\.jianshu\\.io/g) || []).length : 0,
                publishVisible: !!(document.querySelector('a[data-action="publicize"]')
                                   || document.querySelector('a[data-action="compile"]')),
            };
        }""",
        [TITLE_SEL, BODY_SEL, SAVE_STATE_SEL],
    )


def handle_dialogs(page, out: Path) -> str:
    """处理发布后的弹窗：图片上传失败确认 / 发布设置确认。返回动作描述。"""
    actions = []
    for _ in range(8):
        page.wait_for_timeout(1200)
        dialogs = page.locator('[role="dialog"]')
        if dialogs.count() == 0:
            break
        text = dialogs.first.inner_text()
        # 图片上传失败弹窗：点「确认」关闭（此时图片已是简书图床URL，不会触发）
        btn = None
        for label in ("确认发布", "确定发布", "确认", "确定", "发布"):
            cand = dialogs.first.locator(f'button:has-text("{label}"), a:has-text("{label}")')
            if cand.count() > 0:
                btn = cand.first
                break
        if btn is not None:
            try:
                btn.click(timeout=5000)
                actions.append(f"clicked:{text[:40]}")
                page.wait_for_timeout(1500)
            except Exception:
                break
        else:
            # 只有「取消」的提示框，按 Escape
            page.keyboard.press("Escape")
            actions.append("escape")
            page.wait_for_timeout(500)
    snapshot(page, out, "03_after_publish_click.png")
    return ";".join(actions) if actions else "no-dialog"


def verify_published(page, seconds: int = 40) -> dict:
    """轮询等待跳转到文章页。"""
    waited = 0
    result = {"url": page.url, "published": False, "title": None}
    while waited < seconds:
        url = page.url
        if ("/notes/" in url and "writer" not in url) or re.search(r"/p/[0-9a-f]+", url):
            result["url"] = url
            result["published"] = True
            try:
                result["title"] = page.locator("h1").first.inner_text(timeout=5000)
            except Exception:
                pass
            return result
        body = ""
        try:
            body = page.evaluate("() => document.body.innerText.slice(0, 2000)")
        except Exception:
            pass
        if "发布成功" in body or "发布完成" in body:
            result["published"] = True
            result["hint"] = "success-text"
            # 尝试从成功弹窗捕获公开 URL（2026-12-01 优化）
            # 方式1：弹窗里「点击查看文章」链接
            try:
                hrefs = page.evaluate(
                    """() => Array.from(document.querySelectorAll('a[href*="/p/"]'))
                         .map(a => a.href).filter(h => /\\/p\\/[0-9a-f]{20,}/.test(h))"""
                )
                if hrefs:
                    result["url"] = hrefs[0]
                    result["public_url"] = hrefs[0]
                    return result
            except Exception:
                pass
            # 方式2：点「复制链接」读剪贴板
            try:
                copy_btn = page.locator('button, a, span').filter(has_text=re.compile("复制链接"))
                if copy_btn.count() > 0:
                    copy_btn.first.click(timeout=4000)
                    page.wait_for_timeout(600)
                    clip = page.evaluate("() => navigator.clipboard.readText()")
                    if clip and "/p/" in clip:
                        result["public_url"] = clip.strip()
            except Exception:
                pass
            return result
        page.wait_for_timeout(1500)
        waited += 2
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取到的标题")
    ap.add_argument("--writer", default=WRITER_URL, help="简书写作页 URL")
    ap.add_argument("--fill-only", action="store_true", help="只填写并截图，不保存不发布")
    ap.add_argument("--new", action="store_true", help="先点「新建文章」创建空白笔记再发布（避免覆盖已发布笔记）")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--no-upload", action="store_true", help="跳过图片上传（调试用）")
    ap.add_argument("--profile", default=os.environ.get("JIANSHU_PROFILE", ""))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "jianshu"))
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, Path(args.out))
    out: Path = data["out"]
    print(f"TITLE: {data['title']}")
    print(f"TITLE_LEN: {len(data['title'])}")
    print(f"STATS: {data['stats']}")
    print(f"MARKDOWN: {len(data['markdown'])} chars", flush=True)

    profile = args.profile or str(ROOT / "browser_data")
    report: dict = {
        "source": args.url, "title": data["title"], "stats": data["stats"],
        "writer_url": args.writer, "profile": profile,
        "mode": "fill-only" if args.fill_only else "publish",
        "new_article": args.new,
    }

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=profile, headless=False,
            locale="zh-CN", viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(args.writer, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)

            if not wait_login(page, args.login_wait):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成，终止。", flush=True)
                return 2

            page.wait_for_timeout(1500)
            snapshot(page, out, "01_editor.png")

            # ---- 新建文章（--new）：避免覆盖已发布笔记 ----
            if args.new:
                if not start_new_article(page):
                    report["status"] = "new_article_failed"
                    print("FAIL: 未能通过「新建文章」按钮创建空白笔记。", flush=True)
                    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                    return 8
                page.wait_for_timeout(1500)
                print(f"  [新建文章] 已进入空白笔记: {page.url}", flush=True)
                snapshot(page, out, "00_new_article.png")

            # ---- 图片处理：下载 -> 上传简书图床 -> 替换 URL ----
            original_urls = [u for _alt, u in IMG_MD_RE.findall(data["markdown"])]
            # 去重保序
            original_urls = list(dict.fromkeys(original_urls))
            markdown = data["markdown"]
            uploaded_urls: list[str] = []
            if original_urls and not args.no_upload:
                print(f"检测到 {len(original_urls)} 张外链图片，开始转存简书图床...", flush=True)
                dl_map = download_images(markdown, out / "assets")
                local_paths = [dl_map[u] for u in original_urls if u in dl_map]
                uploaded_urls = upload_images(page, local_paths)
                # 只替换成功上传的（按能下载的 URL 顺序对齐）
                dl_urls = [u for u in original_urls if u in dl_map]
                markdown = replace_image_urls(markdown, dl_urls, uploaded_urls)
                (out / "article.md").write_text(markdown, encoding="utf-8")
                report["image_upload"] = {
                    "original": original_urls, "uploaded": uploaded_urls,
                    "downloaded": [str(p) for p in local_paths],
                }

            # ---- 标题 ----
            if page.locator(TITLE_SEL).count() == 0:
                report["status"] = "no-title-input"
                print("FAIL: 未找到标题输入框。", flush=True)
                return 3
            native_set(page, TITLE_SEL, data["title"])
            page.wait_for_timeout(500)

            # ---- 正文（先清空，因为上传图片会往正文追加内容）----
            if page.locator(BODY_SEL).count() == 0:
                report["status"] = "no-body-editor"
                print("FAIL: 未找到正文编辑器。", flush=True)
                return 4
            native_set(page, BODY_SEL, "")
            page.wait_for_timeout(300)
            native_set(page, BODY_SEL, markdown)
            page.wait_for_timeout(1000)

            state = read_editor_state(page)
            report["before"] = state
            print(f"填写结果: {json.dumps(state, ensure_ascii=False)}", flush=True)
            snapshot(page, out, "02_filled.png")

            # 闸门：正文长度比 >= 0.9，无「图片上传失败」
            ratio = state["bodyLen"] / max(len(markdown), 1)
            if state["title"] != data["title"] or ratio < 0.9 or state["brokenImages"] > 0:
                report["status"] = "fill_mismatch"
                print(f"FAIL: 填写校验未通过（title_match={state['title']==data['title']}, ratio={ratio:.3f}, broken={state['brokenImages']}）", flush=True)
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                return 5

            if args.fill_only:
                report["status"] = "fill_only"
                print("[fill-only] 已填写，未发布。", flush=True)
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                return 0

            # ---- 发布（兼容「发布文章」publicize /「发布更新」compile）----
            pub, pub_sel = find_publish_button(page)
            if pub is None:
                report["status"] = "no-publish-button"
                print("FAIL: 未找到发布按钮（publicize / compile）。", flush=True)
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                return 6
            print(f"  发布按钮: {pub_sel}", flush=True)
            report["publish_selector"] = pub_sel
            pub.click(timeout=10000)
            report["publish_action"] = handle_dialogs(page, out)

            verified = verify_published(page)
            report["after"] = verified
            report["status"] = "published" if verified["published"] else "unknown"
            snapshot(page, out, "04_final.png")
            print(f"发布结果: {json.dumps(verified, ensure_ascii=False)}", flush=True)

            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"REPORT: {out / 'report.json'}", flush=True)
            return 0 if report["status"] == "published" else 7
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
