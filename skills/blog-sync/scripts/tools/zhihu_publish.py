"""博客园文章 → 知乎个人文章栏（Playwright 版，实战验证）。

用法:
    python tools/zhihu_publish.py <博客园文章URL> [--draft] [--probe]

流程: 抓取 → 清理成知乎富文本 → 复用 browser_data 登录态 → 填标题/正文
      → 点发布 → 确认文章页 → 生成报告

与旧的 tools/zhihu_sync.py（agent-browser 路线）的区别见 SKILL.md。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bs4 import BeautifulSoup, NavigableString  # noqa: E402

from core.article_fetcher import CnblogsFetcher  # noqa: E402
from browser.browser_manager import BrowserManager  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

TITLE_SEL = 'textarea[placeholder*="请输入标题"]'
CONTENT_SEL = '[contenteditable="true"].public-DraftEditor-content'
WRITE_URL = "https://zhuanlan.zhihu.com/write"
OUT = ROOT / "outputs" / "zhihu_publish"

INLINE_TOKEN = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")


# --------------------------------------------------------------------------
# 内容清理
# --------------------------------------------------------------------------
def _inline_md_to_tags(soup: BeautifulSoup, text_node: NavigableString) -> list:
    """把文本节点里的字面 **加粗** / `代码` 转成真正的 HTML 标签。"""
    parts = []
    for chunk in INLINE_TOKEN.split(str(text_node)):
        if not chunk:
            continue
        if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
            tag = soup.new_tag("strong")
            tag.string = chunk[2:-2]
            parts.append(tag)
        elif chunk.startswith("`") and chunk.endswith("`") and len(chunk) > 2:
            tag = soup.new_tag("code")
            tag.string = chunk[1:-1]
            parts.append(tag)
        else:
            parts.append(NavigableString(chunk))
    return parts


def clean_for_zhihu(html_fragment: str) -> tuple[str, int]:
    """把博客园正文 HTML 清理成知乎富文本，返回 (html, 图片数)。

    关键点（踩过的坑）：
    - 图片是 data-src 懒加载，不转成 src 会整批丢失
    - 字面 Markdown 标记会触发知乎「是否解析 Markdown」确认框，卡住发布
    - 字面 Markdown 转换必须跳过 pre/code，否则破坏代码块
    - 标题层级自适应压缩，保证正文从 h2 开始
    """
    soup = BeautifulSoup(html_fragment, "lxml")
    body = soup.find(id="cnblogs_post_body") or soup

    # 1. 命令行若被原文塞进 blockquote，转成可复制代码块
    for bq in list(body.find_all("blockquote")):
        txt = bq.get_text("", strip=False).replace("\xa0", " ").strip()
        if txt.lstrip().startswith(("az ", "kubectl ", "docker ", "pip ", "bash ", "$ ")):
            pre = soup.new_tag("pre")
            code = soup.new_tag("code")
            code["class"] = "language-bash"
            code.string = txt
            pre.append(code)
            bq.replace_with(pre)

    # 2. 懒加载图片 data-src -> src
    for img in body.find_all("img"):
        src = img.get("data-src") or img.get("data-original") or img.get("src")
        if src:
            img["src"] = src
        for attr in ("data-src", "data-original", "class", "loading", "style", "height", "width"):
            img.attrs.pop(attr, None)
    img_count = len(body.find_all("img"))

    # 3. 标题层级自适应：最小层级映射到 h2
    headings = body.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
    if headings:
        min_level = min(int(h.name[1]) for h in headings)
        for h in headings:
            new_level = min(int(h.name[1]) - min_level + 2, 4)
            h.name = f"h{new_level}"
            h.attrs.pop("class", None)
            h.attrs.pop("id", None)
            h.attrs.pop("data-heading-level", None)

    # 4. 空块删除
    for tag in list(body.find_all(["div", "p"])):
        text = tag.get_text(strip=True).replace("\xa0", "").strip()
        if not text and not tag.find(["img", "pre", "code", "blockquote", "ul", "ol", "table", "h2", "h3", "h4"]):
            tag.decompose()

    # 5. div 拆成语义块（保留内部 strong/code/a 等内联标签）
    for div in list(body.find_all("div")):
        if div.find(["h2", "h3", "h4", "p", "ul", "ol", "blockquote", "pre", "img", "table"]):
            div.unwrap()
        else:
            div.name = "p"

    for br in list(body.find_all("br")):
        br.decompose()

    # 6. 字面 Markdown -> 富文本，跳过 pre/code 内的文本
    for node in list(body.find_all(string=True)):
        if not isinstance(node, NavigableString):
            continue
        if any(parent.name in ("pre", "code") for parent in node.parents):
            continue
        if "**" in str(node) or "`" in str(node):
            node.replace_with(*_inline_md_to_tags(soup, node))

    # 7. 清除博客园编辑器残留属性（2026-12-01 /p/23842968 实战）
    #    博客园正文会带 <span style="color: rgba(0,0,0,1)">、<p class="code-line"
    #    data-line="32" dir="auto"> 等编辑器属性；知乎会忽略它们，但会污染富文本 HTML，
    #    且个别情况下 style 会覆盖知乎主题色。统一清掉非语义属性。
    for el in list(body.find_all(True)):
        if el.name in ("pre", "code"):
            keep = {"class"} if el.name == "code" else set()
        else:
            keep = {"href", "src", "alt", "title"} if el.name in ("a", "img") else set()
        for attr in list(el.attrs):
            if attr not in keep:
                el.attrs.pop(attr, None)
        # 空 span 直接拆包，避免残留无意义内联节点
        if el.name == "span" and not el.attrs:
            el.unwrap()

    # 8. 修复嵌套 <p>（博客园「参考资料」区会出现 <p><p>…</p><p>…</p></p>，
    #    知乎 Draft.js 对非法嵌套 p 的处理不稳定，拆成同级 p）
    for p in list(body.find_all("p")):
        if p.find("p", recursive=False):
            p.unwrap()

    html = body.decode_contents()
    html = re.sub(r"\n\s*\n", "\n", html)
    html = html.replace("\\--", "--")
    return html.strip(), img_count


def fit_title(title: str, max_len: int = 100) -> str:
    """知乎标题上限 100 字；超限会让发布按钮 disabled 并提示「标题格式不正确」。
    优先在标点处截断，保留核心信息。"""
    if len(title) <= max_len:
        return title
    cut = title[:max_len]
    for sep in ("（", "(", "：", ":", "，", ",", " "):
        pos = cut.rfind(sep)
        if pos >= max_len // 2:
            return cut[:pos].rstrip("：:，, （(")
    return cut


def fetch_clean(url: str) -> dict:
    canon = canonical_for(url)
    if canon:
        raw_title = canon["title"]
        body_html = canon["body_html"]
        match = re.search(r"/p/(\d+)", url)
        post_id = canon.get("post_id") or (match.group(1) if match else "article")
        date_created = canon.get("fetched_at", "")
    else:
        fetcher = CnblogsFetcher("lulight")
        article = fetcher.fetch_article_by_url(url)
        raw_title = article.title
        body_html = article.content_html
        post_id = article.post_id
        date_created = article.date_created
    html, img_count = clean_for_zhihu(body_html)
    title = fit_title(raw_title)
    if title != raw_title:
        print(f"  注意: 原标题 {len(raw_title)} 字超过知乎 100 字上限，已调整为 {len(title)} 字", flush=True)
        print(f"  原标题: {raw_title}", flush=True)
        print(f"  调整后: {title}", flush=True)
    return {
        "post_id": post_id,
        "title": title,
        "original_title": raw_title,
        "url": url,
        "date": date_created,
        "html": html,
        "images": img_count,
    }


# --------------------------------------------------------------------------
# 浏览器发布
# --------------------------------------------------------------------------
async def paste_html(page, html: str):
    editor = await page.query_selector(CONTENT_SEL)
    if not editor:
        raise RuntimeError("未找到正文编辑器")
    await editor.click()
    await page.wait_for_timeout(300)
    await page.evaluate(
        """async (html) => {
            const blob = new Blob([html], {type: 'text/html'});
            const item = new ClipboardItem({
                'text/html': blob,
                'text/plain': new Blob([html.replace(/<[^>]+>/g,'')], {type:'text/plain'})
            });
            await navigator.clipboard.write([item]);
        }""",
        html,
    )
    await page.keyboard.press("Control+v")
    await page.wait_for_timeout(4000)


async def inspect(page) -> dict:
    return await page.evaluate(
        """() => {
            const ed = document.querySelector('[contenteditable="true"].public-DraftEditor-content');
            return {
                title: document.querySelector('textarea[placeholder*="请输入标题"]')?.value || '',
                textLen: ed ? ed.innerText.length : 0,
                headings: ed ? [...ed.querySelectorAll('h2,h3')].map(h => h.innerText) : [],
                codeBlocks: ed ? ed.querySelectorAll('pre').length : 0,
                images: ed ? ed.querySelectorAll('img').length : 0,
                hasParseConfirm: document.body.innerText.includes('确认并解析')
            };
        }"""
    )


def _clean_btn_text(t: str) -> str:
    """去掉零宽字符等不可见字符后再比对按钮文本。"""
    return re.sub(r"[\u200b\u200c\u200d\ufeff\n\r\t ]", "", t or "")


async def click_by_text(page, text: str, retries: int = 3) -> bool:
    """点击文本匹配的按钮。用 Playwright 文本选择器，避免自己比对时
    被零宽字符/换行/浮层干扰。"""
    import asyncio
    # 选择器同时匹配精确文本与包含文本（知乎按钮常带 \u200b 前缀）
    selectors = [
        f"button:has-text('{text}')",
        f"[role='button']:has-text('{text}')",
    ]
    for attempt in range(retries):
        for sel in selectors:
            try:
                loc = page.locator(sel).last
                if await loc.count() == 0:
                    continue
                await loc.click(timeout=5000)
                return True
            except Exception:
                continue
        if attempt < retries - 1:
            await asyncio.sleep(2)
    return False


async def ensure_login(page, timeout: int = 0) -> bool:
    # 博文分身 Agent 可对认证不通过的平台传入更长的人工登录等待窗口（如 600s）
    if not timeout:
        try:
            timeout = int(os.environ.get("BLOGSYNC_LOGIN_WAIT", "300"))
        except (TypeError, ValueError):
            timeout = 300
    await page.goto(WRITE_URL, timeout=60000)
    await page.wait_for_timeout(3500)
    if await page.query_selector(TITLE_SEL):
        return True
    print("\n[需要登录] 浏览器已打开，请在知乎页面扫码/登录。", flush=True)
    waited = 0
    while waited < timeout:
        await page.wait_for_timeout(5000)
        waited += 5
        if await page.query_selector(TITLE_SEL):
            print("[登录成功]", flush=True)
            return True
        if waited % 30 == 0:
            print(f"  等待登录 {waited}/{timeout}s", flush=True)
    return False


async def publish_one(page, item: dict, draft: bool) -> dict:
    print("\n" + "=" * 70, flush=True)
    print(f"文章: {item['title']}", flush=True)
    print(f"正文 HTML: {len(item['html'])} 字符 / 图片 {item['images']} 张", flush=True)

    await page.goto(WRITE_URL, timeout=60000)
    await page.wait_for_timeout(3500)
    box = await page.query_selector(TITLE_SEL)
    if not box:
        raise RuntimeError("未找到标题框（可能被风控或页面改版）")
    await box.fill(item["title"])
    await page.wait_for_timeout(500)
    await paste_html(page, item["html"])

    info = await inspect(page)
    print("填写结果:", json.dumps(info, ensure_ascii=False), flush=True)
    expected = len(re.sub(r"<[^>]+>", "", item["html"]))
    if info["textLen"] < expected * 0.7:
        raise RuntimeError(f"正文粘贴不完整（约 {expected} 字，实际 {info['textLen']} 字）")

    if draft:
        print("[草稿模式] 未点击发布", flush=True)
        return {"status": "draft", **info}

    # 点击发布：优先用 Playwright 定位器；失败则用 JS 直接 click 绕过浮层遮挡
    clicked = await click_by_text(page, "发布")
    if not clicked:
        js_result = await page.evaluate(
            """() => {
                const btns = [...document.querySelectorAll('button')]
                    .filter(b => (b.innerText||'').replace(/[\\u200b\\s]/g,'') === '发布');
                if (!btns.length) return 'NO_BTN';
                btns[btns.length-1].click();
                return 'JS_CLICKED';
            }"""
        )
        print(f"  定位器失败，JS 点击结果: {js_result}", flush=True)
        clicked = js_result == "JS_CLICKED"
    if not clicked:
        raise RuntimeError("未找到发布按钮")
    print("已点击发布，等待跳转...", flush=True)

    # 轮询直到离开 /edit，处理「确认并解析」兜底。
    # 用 asyncio.sleep 而非 page.wait_for_timeout：发布触发页面跳转时后者会抛 Target closed。
    import asyncio
    url = ""
    for i in range(40):  # 最多 80 秒
        await asyncio.sleep(2)
        try:
            url = page.url
            cur_info = await inspect(page)
            if cur_info:
                info = cur_info
        except Exception:
            continue  # 页面正在跳转，下一轮再读
        if info.get("hasParseConfirm"):
            print("  检测到 Markdown 解析确认框，点击「确认并解析」", flush=True)
            try:
                await click_by_text(page, "确认并解析")
                await asyncio.sleep(2)
                await click_by_text(page, "发布")
            except Exception:
                pass
            continue
        if "/edit" not in url and "/p/" in url:
            break
        if i % 5 == 0:
            print(f"  {i*2+2}s url={url}", flush=True)

    result = {"status": "unknown", "url": url, **info}
    # 反爬/跳转异常时 URL 可能停在 /edit，但 just_published 是知乎的发布成功标记
    if "just_published" in url:
        m = re.search(r"https://zhuanlan\.zhihu\.com/p/\d+", url)
        result["status"] = "published"
        result["url"] = m.group(0) if m else url.split("?")[0]
        print(f"发布成功(just_published): {result['url']}", flush=True)
        return result
    if "/p/" in url and "/edit" not in url:
        result["status"] = "published"
        result["url"] = re.search(r"https://zhuanlan\.zhihu\.com/p/\d+", url).group(0)
        print(f"发布成功: {result['url']}", flush=True)
    else:
        print(f"发布未确认，当前 URL: {url}", flush=True)
    return result


async def async_run(items: list, draft: bool):
    config = __import__("yaml").safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    profile = os.environ.get("ZHIHU_PROFILE", "").strip()
    if profile:
        config.setdefault("browser", {})["data_dir"] = profile
    bm = BrowserManager(config)
    await bm.init_browser()
    results = []
    try:
        page = await bm._context.new_page()
        if not await ensure_login(page):
            raise RuntimeError("登录超时")
        for item in items:
            try:
                res = await publish_one(page, item, draft)
            except Exception as exc:
                res = {"status": "error", "error": str(exc)}
                print(f"  失败: {exc}", flush=True)
            res["title"] = item["title"]
            res["source"] = item["url"]
            results.append(res)
        try:
            await page.close()
        except Exception:
            pass
    finally:
        try:
            await bm.close_browser()
        except Exception:
            pass
    return results


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="博客园文章同步到知乎（Playwright）")
    parser.add_argument("url", help="博客园文章地址")
    parser.add_argument("--title", help="覆盖标题（原标题超 100 字时手动指定合规版本）")
    parser.add_argument("--draft", action="store_true", help="只填写不发布")
    parser.add_argument("--probe", action="store_true", help="仅抓取并输出清理后的 HTML")
    args = parser.parse_args(argv[1:])

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    item = fetch_clean(args.url)
    if args.title:
        if len(args.title) > 100:
            raise SystemExit(f"指定的标题仍超过 100 字（{len(args.title)} 字），请缩短")
        item["title"] = args.title
        print(f"使用指定标题: {item['title']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{item['post_id']}.html").write_text(item["html"], encoding="utf-8")
    (OUT / f"{item['post_id']}.json").write_text(
        json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"标题: {item['title']}")
    print(f"正文: {len(re.sub(r'<[^>]+>', '', item['html']))} 字 / 图片 {item['images']} 张")
    print(f"清理后 HTML: {OUT / (item['post_id'] + '.html')}")

    if args.probe:
        return 0

    import asyncio
    results = asyncio.run(async_run([item], args.draft))
    res = results[0]

    report = "\n".join([
        "# 知乎同步报告", "",
        f"- 源文章：{args.url}",
        f"- 标题：{item['title']}",
        f"- 状态：{res['status']}",
        f"- 知乎地址：{res.get('url', '（无）')}",
        f"- 正文字数：{len(re.sub(r'<[^>]+>', '', item['html']))}",
        f"- 图片数量：{item['images']}",
        f"- 同步时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
    ])
    report_path = OUT / f"{item['post_id']}-report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"\n报告: {report_path}")
    return 0 if res["status"] in ("published", "draft") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
