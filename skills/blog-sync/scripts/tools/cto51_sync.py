"""博客园文章 -> 51CTO 个人博客空间 发布工具（v2.0 多篇 / 格式校验版）。

用法:
    python tools/cto51_sync.py <cnblogs-url> [<cnblogs-url> ...]
        [--probe] [--draft] [--login-wait 600] [--keep-open]
        [--update <blog_id>] [--mode html|markdown]

v2.0 迭代要点（基于 2026-11-22 三轮 DOM 探针）:
    * 不再依赖单篇文章的硬编码中间文件；每篇按 article_id 独立产出
    * 专用清理器 cto51_clean：data-src 图片、语言标注搬到 <pre>、标题层级自适应
    * 保留原生 <pre><code>（WuKong 会转成 CodeMirror 代码块），不再降级 blockquote
    * 粘贴后等待图片转存完成，发布前后双重格式校验（代码块/图片/表格/字数）
    * 一次启动浏览器，可连续发布多篇文章
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import re
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402
from browser.browser_manager import BrowserManager  # noqa: E402
import fetch_cnblogs  # noqa: E402
import cto51_clean  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402

WRITE_URL = "https://blog.51cto.com/blogger/publish?old=1&newBloger=2"
OUT = ROOT / "outputs" / "51cto"


class SyncError(RuntimeError):
    pass


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def article_id(url: str) -> str:
    m = re.search(r"/p/(\d+)", url)
    return m.group(1) if m else re.sub(r"\W+", "_", url)[-24:]


# --------------------------------------------------------------------------
# 内容准备
# --------------------------------------------------------------------------
def to_markdown(cleaned_html: str) -> str:
    """把清理后 HTML 转成 Markdown 备份（仅存档，不用于发布）。"""
    blocks: list[str] = []

    def keep(m: re.Match) -> str:
        text = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        lang = m.group(1) or ""
        blocks.append(f"\n\n```{lang}\n{text}\n```\n\n")
        return f"\n\nMDCODEBLOCK{len(blocks) - 1}\n\n"

    src = re.sub(
        r'<pre(?: class="language-([^"]+)")?[^>]*><code>(.*?)</code></pre>',
        keep,
        cleaned_html,
        flags=re.S,
    )
    import html2text

    conv = html2text.HTML2Text()
    conv.body_width = 0
    conv.protect_links = True
    conv.wrap_links = False
    conv.mark_code = False
    md = conv.handle(src).strip()
    md = re.sub(r"\n{4,}", "\n\n\n", md)
    for i, block in enumerate(blocks):
        md = md.replace(f"MDCODEBLOCK{i}", block)
    return md


def prepare_article(url: str, title_override: str | None = None) -> dict:
    """抓取 + 清理，返回文章数据与独立的输出目录。"""
    pid = article_id(url)
    out_dir = OUT / pid
    out_dir.mkdir(parents=True, exist_ok=True)

    canon = canonical_for(url)
    if canon:
        title = title_override or canon["title"]
        body = canon["body_html"]
    else:
        page_html = fetch_cnblogs.fetch(url)
        title = title_override or fetch_cnblogs.extract_title(page_html)
        body = fetch_cnblogs.extract_body(page_html)
    result = cto51_clean.clean(body, url)
    cleaned = result["html"]
    stats = result["stats"]

    (out_dir / "article.html").write_text(cleaned, encoding="utf-8")
    (out_dir / "article.md").write_text(to_markdown(cleaned), encoding="utf-8")
    (out_dir / "source.json").write_text(
        json.dumps(
            {"title": title, "source": url, "stats": stats},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "id": pid,
        "title": title,
        "html": cleaned,
        "stats": stats,
        "source": url,
        "out_dir": out_dir,
    }


# --------------------------------------------------------------------------
# 浏览器探测与登录
# --------------------------------------------------------------------------
DETECT_JS = """() => {
  const vis = e => !!(e && e.offsetParent !== null);
  const desc = e => ({
    tag: e.tagName, id: e.id || '',
    ph: e.getAttribute('placeholder') || e.getAttribute('data-placeholder') || '',
    cls: String(e.className || '').slice(0, 120),
    visible: vis(e), outer: (e.outerHTML || '').slice(0, 220)
  });
  return {
    url: location.href, title: document.title,
    inputs: [...document.querySelectorAll('input,textarea')].map(desc).slice(0, 40),
    editables: [...document.querySelectorAll('[contenteditable]')].map(desc).slice(0, 20),
    buttons: [...document.querySelectorAll('button,input[type=button],a.btn,[class*=btn]')]
      .filter(vis).map(e => ({text:(e.innerText||e.value||'').trim().slice(0,40)}))
      .filter(x => x.text).slice(0, 50),
    bodyText: (document.body.innerText || '').slice(0, 600)
  };
}"""


async def detect(page) -> dict:
    """探测页面状态；登录跳转瞬间可能销毁执行上下文，不能让等待人工登录整体崩溃。"""
    try:
        return await page.evaluate(DETECT_JS)
    except Exception as exc:
        msg = str(exc)
        if any(
            token in msg
            for token in ("Execution context was destroyed", "Target closed", "Cannot find context")
        ):
            return {"url": getattr(page, "url", ""), "title": "", "bodyText": "", "inputs": [], "editables": []}
        raise


def is_login_page(url: str, body_text: str = "") -> bool:
    return (
        "home.51cto.com" in url
        or "login" in url.lower()
        or "安全验证" in body_text
        or ("微信扫码登录" in body_text and "发布" not in body_text)
    )


async def wait_for_login(page, timeout: int, target_url: str = WRITE_URL) -> bool:
    print("\n" + "!" * 70, flush=True)
    print("[需要登录] 51CTO 发布页要求登录，且带滑块安全验证。", flush=True)
    print("           请在弹出的 Chrome 窗口中手动完成登录（扫码/密码/短信均可）。", flush=True)
    print(f"           登录成功后脚本会自动继续，最长等待 {timeout} 秒。", flush=True)
    print("!" * 70 + "\n", flush=True)

    started = time.monotonic()
    last_notice = 0
    while time.monotonic() - started < timeout:
        await page.wait_for_timeout(3000)
        info = await detect(page)
        if not is_login_page(page.url, info.get("bodyText", "")) and "blog.51cto.com" in page.url:
            if any(e["visible"] for e in info["editables"]) or any(
                "标题" in e["ph"] for e in info["inputs"]
            ):
                print("[登录成功] 已进入 51CTO 文章编辑页。", flush=True)
                return True
            try:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(2500)
            except Exception:
                pass
            continue
        elapsed = int(time.monotonic() - started)
        if elapsed - last_notice >= 20:
            last_notice = elapsed
            print(f"  等待登录中... {elapsed}/{timeout}s  url={page.url[:90]}", flush=True)
    print("[登录超时] 未检测到登录成功。", flush=True)
    return False


# --------------------------------------------------------------------------
# 填写内容
# --------------------------------------------------------------------------
async def dismiss_overlays(page) -> None:
    """关闭引导弹窗/遮罩：点关闭文字 + 兜底强制移除固定定位遮罩层。

    51CTO 已知变体：新功能引导（跳过 1/2、2/2）、``div.dialog-tip`` 提示层、
    草稿恢复提示。**fixed 定位元素的 offsetParent 可能为 null**，早期用
    ``offsetParent !== null`` 判可见会漏掉它们，导致 fill_title 的 click 被
    遮挡 30s 超时。这里统一用 getBoundingClientRect() 判可见。
    """
    CLOSE_JS = """() => {
        const visible = e => {
            if (!e) return false;
            const r = e.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return false;
            const cs = getComputedStyle(e);
            return cs.visibility !== 'hidden' && cs.display !== 'none';
        };
        const closeText = /^(跳过|我知道了|知道了|关闭|确定|取消|继续|下一步|×|✕)$/;
        const masks = [...document.querySelectorAll('div,section')].filter(e =>
            visible(e) && /(dialog|mask|guide|modal|popup|overlay)/i.test(String(e.className || ''))
            && (getComputedStyle(e).position === 'fixed' || getComputedStyle(e).position === 'absolute'));
        const scopes = masks.length ? masks : [document];
        for (const scope of scopes) {
            const btn = [...scope.querySelectorAll('a,button,span,div,li,i')].find(e =>
                visible(e) && e.children.length === 0 && closeText.test((e.innerText || '').trim()));
            if (btn) { btn.click(); return true; }
        }
        return false;
    }"""
    for _ in range(5):
        if not await page.evaluate(CLOSE_JS):
            break
        await page.wait_for_timeout(500)
    # 兜底：仍残留的遮挡层直接从 DOM 移除（引导层纯 UI，移除不影响编辑与发布）
    removed = await page.evaluate("""() => {
        let n = 0;
        for (const e of [...document.querySelectorAll(
                '[class*=dialog],[class*=mask],[class*=guide],[class*=modal],[class*=overlay],[class*=popup]')]) {
            const r = e.getBoundingClientRect();
            if (r.width < 50 || r.height < 50) continue;
            const cs = getComputedStyle(e);
            if (cs.position !== 'fixed' && cs.position !== 'absolute') continue;
            if (e.querySelector('#title') || e.querySelector('#container')) continue;
            e.remove(); n++;
        }
        return n;
    }""")
    if removed:
        print(f"  [弹窗] 强制移除 {removed} 个遮挡节点", flush=True)
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(300)


def fit_title(title: str, limit: int = 100) -> str:
    """51CTO 标题框 ``maxlength="100"``：超长时按语义边界回退，避免半个单词/半个括号。

    实测 /p/23783276 原标题 106 字，直接 fill 会被浏览器硬截成 ``...code_chal``。
    规则：先截到 limit；若留下未闭合的括号，回退到该开括号之前；否则回退到
    最近的空白/标点边界（只回退很短一段，避免把标题削掉太多）。
    """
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
        m = list(re.finditer(r"[\s,，。:：;；、)）】》]", cut))
        if m and 0 < len(cut) - m[-1].end() < 24:
            cut = cut[:m[-1].end()]
    return cut.rstrip(" ,，:：;；、(（").strip()


async def fill_title(page, title: str) -> str:
    """填入标题并返回**实际使用**的标题（可能因 100 字上限被截断）。"""
    el = await page.query_selector('input[placeholder*="标题"], #title')
    if not el or not await el.is_visible():
        raise SyncError("未找到标题输入框")
    fitted = fit_title(title)
    if fitted != title.strip():
        print(f"  [标题] 超出 51CTO 100 字上限，语义截断为 {len(fitted)} 字: {fitted}",
              flush=True)
    # fill() 会自动清空并填入，无需先 click —— click 可能被引导弹窗遮挡而超时
    try:
        await el.fill(fitted)
    except Exception:
        await dismiss_overlays(page)
        await el.fill(fitted)
    await page.wait_for_timeout(400)
    readback = await el.input_value()
    if fitted not in (readback or ""):
        raise SyncError(f"标题读回不一致(期望 {len(fitted)} 字): {readback[:100]}")
    print(f"  标题已填入: {readback[:70]}", flush=True)
    return fitted


async def paste_html(page, content: str) -> None:
    """真实剪贴板 text/html + text/plain，Ctrl+V 粘贴。"""
    editor = await page.query_selector("#container[contenteditable='true']")
    if not editor:
        raise SyncError("未找到 #container 编辑器")
    # 用 focus() 而非 click()，同样避免被浮层遮挡
    await page.evaluate(
        "() => { const e = document.querySelector(\"#container[contenteditable='true']\"); if (e) e.focus(); }"
    )
    await page.wait_for_timeout(250)
    plain = re.sub(r"<[^>]+>", "", content)
    await page.evaluate(
        """async ({html, plain}) => {
            await navigator.clipboard.write([new ClipboardItem({
                'text/html': new Blob([html], {type: 'text/html'}),
                'text/plain': new Blob([plain], {type: 'text/plain'})
            })]);
        }""",
        {"html": content, "plain": plain},
    )
    await page.keyboard.press("Control+a")
    await page.keyboard.press("Control+v")
    await page.wait_for_timeout(2500)


EDITOR_STATE_JS = """() => {
  const ed = document.querySelector('#container');
  if (!ed) return {error: 'no editor'};
  const cards = [...ed.querySelectorAll('[data-card-key]')];
  const decode = c => {
    let v = c.getAttribute('data-card-value') || '';
    try { return JSON.parse(decodeURIComponent(v.replace(/^data:/, ''))); }
    catch (e) { return {}; }
  };
  const codeCards = cards.filter(c => c.getAttribute('data-card-key') === 'codeblock');
  const imgCards = cards.filter(c => c.getAttribute('data-card-key') === 'image');
  // CodeMirror 可能只渲染可视行，用卡片里的原始 code 字段判断内容是否完整更可靠
  const codeChars = codeCards.reduce((n, c) =>
      n + (decode(c).code || '').replace(/\\s+/g, '').length, 0);
  const cardTypes = cards.reduce((o, c) => {
      const k = c.getAttribute('data-card-key') || '?';
      o[k] = (o[k] || 0) + 1; return o;
  }, {});
  return {
    textLen: (ed.innerText || '').length,
    codeChars,
    codeCards: codeCards.length,
    languages: codeCards.map(c => decode(c).mode || 'plain'),
    imageCards: imgCards.length,
    imagesDone: imgCards.filter(c => decode(c).status === 'done').length,
    cardTypes,
    tables: ed.querySelectorAll('table').length,
    tableTextLen: [...ed.querySelectorAll('table')]
        .reduce((n, t) => n + (t.innerText || '').length, 0),
    blockquotes: ed.querySelectorAll('blockquote').length,
    headings: ed.querySelectorAll('h2,h3,h4').length,
    inlineCode: [...ed.querySelectorAll('code')].filter(c => !c.closest('[data-card-key="codeblock"]')).length
  };
}"""


async def editor_state(page) -> dict:
    return await page.evaluate(EDITOR_STATE_JS)


async def wait_images_ready(page, expected: int, timeout: int = 90) -> dict:
    """轮询等待外链图片转存到 51CTO 图床完成。"""
    waited = 0
    state = {}
    while waited < timeout:
        state = await editor_state(page)
        if state.get("imageCards", 0) >= expected and state.get("imagesDone", 0) >= expected:
            return state
        await page.wait_for_timeout(3000)
        waited += 3
    print(f"  [警告] 图片转存等待 {timeout}s 后仍未全部完成: {state}", flush=True)
    return state


# --------------------------------------------------------------------------
# 发布
# --------------------------------------------------------------------------
async def visible_action_texts(page) -> list[str]:
    return await page.evaluate(
        """() => [...document.querySelectorAll('button,input[type=button],input[type=submit],a,[class*=btn]')]
            .filter(e => { const r = e.getBoundingClientRect();
                return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; })
            .map(e => ((e.innerText || e.value || '').trim()))
            .filter(t => t && t.length < 30)"""
    )


async def click_by_text(page, keywords: list[str], extra_selectors: list[str] | None = None) -> str | None:
    for sel in extra_selectors or []:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible():
                text = (await el.inner_text()).strip()
                await el.click(timeout=10000)
                return text or sel
        except Exception:
            continue
    for kw in keywords:
        hit = await page.evaluate(
            """(kw) => {
                const els = [...document.querySelectorAll('button,input[type=button],input[type=submit],a,[class*=btn]')];
                const m = els.find(e => {
                    const t = ((e.innerText || e.value || '').trim());
                    const r = e.getBoundingClientRect();
                    return t === kw && r.width > 0 && r.height > 0 &&
                           getComputedStyle(e).visibility !== 'hidden';
                });
                if (!m) return null;
                m.click();
                return ((m.innerText || m.value || '').trim());
            }""",
            kw,
        )
        if hit:
            return hit
    return None


async def publish_flow(page) -> dict:
    """点击发布文章 + 基础信息确认弹窗，返回 blog_id。"""
    clicked = await click_by_text(page, ["发布文章"], extra_selectors=[".edit-submit"])
    if not clicked:
        raise SyncError("未找到「发布文章」按钮")
    print(f"  已点击: {clicked}", flush=True)
    await page.wait_for_timeout(2500)

    for i in range(4):
        info = await detect(page)
        texts = await visible_action_texts(page)
        print(f"  发布步骤 {i} 按钮: {texts[:14]}", flush=True)
        if "/blogger/success/" in page.url or any(
            k in info.get("bodyText", "") for k in ("发布成功", "审核中", "已发布")
        ):
            break
        action = None
        # 「继续发布」是发文助手内容检测弹窗的放行按钮（大文章常见）
        for key in ["确认发布", "确定发布", "立即发布", "继续发布", "保存修改",
                    "保存并发布", "确定", "提交", "完成", "发布"]:
            if key in texts and await click_by_text(page, [key]):
                action = key
                break
        if not action and "下一步" in texts:
            action = "下一步" if await click_by_text(page, ["下一步"]) else None
        if not action:
            break
        print(f"  -> 点击: {action}", flush=True)
        await page.wait_for_timeout(3000)

    m = re.search(r"/blogger/success/(\d+)", page.url)
    blog_id = m.group(1) if m else ""
    status = "published" if blog_id else "unknown"

    # 从成功页「复制链接」按钮读取剪贴板，拿到真实公开地址（不硬编码 uid）
    public_url = ""
    if blog_id:
        try:
            await page.evaluate(
                "() => [...document.querySelectorAll('*')]"
                ".find(e => (e.innerText || '').trim() === '复制链接')?.click()"
            )
            await page.wait_for_timeout(900)
            public_url = await page.evaluate("async () => await navigator.clipboard.readText()")
        except Exception:
            pass
        # 剪贴板可能残留粘贴时的正文，必须校验形态
        if not (
            public_url.startswith("https://blog.51cto.com/")
            and len(public_url) < 160
            and "\n" not in public_url
        ):
            public_url = ""
    print(f"  发布结果: {status} / {page.url}", flush=True)
    return {
        "status": status, "blog_id": blog_id, "url": page.url,
        "public_url": public_url,
    }


async def verify_published(page, blog_id: str) -> dict:
    """打开发布后的编辑页读回内容，确认格式未丢失。"""
    await page.goto(
        f"https://blog.51cto.com/blogger/publish/{blog_id}",
        wait_until="domcontentloaded",
        timeout=60000,
    )
    await page.wait_for_timeout(3000)
    state = await editor_state(page)
    title = await page.evaluate(
        "() => (document.querySelector('#title')||{}).value || ''"
    )
    return {"title": title, **state}


# --------------------------------------------------------------------------
# 单篇发布
# --------------------------------------------------------------------------
async def publish_one(page, art: dict, args, login_checked: bool) -> dict:
    pid, out_dir = art["id"], art["out_dir"]
    stats = art["stats"]
    print("\n" + "#" * 74, flush=True)
    print(f"# [{pid}] {art['title']}", flush=True)
    print(
        f"# 期望: {stats['chars']} 字 / {stats['code_blocks']} 代码块 / "
        f"{stats['images']} 图(GIF {stats['gifs']}) / {stats['tables']} 表 / "
        f"{stats['headings']} 标题",
        flush=True,
    )

    target = (
        f"https://blog.51cto.com/blogger/publish/{args.update}"
        if args.update
        else WRITE_URL
    )
    # 避免「离开页面」确认框阻塞导航（dialog 已注册自动 accept，这里再清一次钩子）
    try:
        await page.evaluate("() => { window.onbeforeunload = null; }")
    except Exception:
        pass
    await page.goto(target, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(2500)

    if is_login_page(page.url, (await page.locator("body").inner_text())[:600]):
        if not await wait_for_login(page, args.login_wait, target):
            raise SyncError("等待登录超时")
    (out_dir / "editor_dom.json").write_text(
        json.dumps(await detect(page), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    await page.screenshot(path=str(out_dir / "01_editor_loaded.png"))

    if args.probe:
        print("  [探测模式] 已保存 DOM 与截图，未填写/发布。")
        return {"id": pid, "status": "probed"}

    await dismiss_overlays(page)
    used_title = await fill_title(page, art["title"])
    await dismiss_overlays(page)  # 引导层可能延迟出现，粘贴前再清一次
    await paste_html(page, art["html"])
    await wait_images_ready(page, stats["images"], timeout=90)
    pre_state = await editor_state(page)
    print(f"  发布前编辑器实测: {json.dumps(pre_state, ensure_ascii=False)}", flush=True)
    await page.screenshot(path=str(out_dir / "02_content_filled.png"))

    # 格式闸门：代码块数量/内容、图片数量明显缺失则不发布
    problems = []
    if pre_state.get("codeCards", 0) < stats["code_blocks"] * 0.8:
        problems.append(f"代码块 {pre_state.get('codeCards')}/{stats['code_blocks']}")
    if stats.get("code_chars") and pre_state.get("codeChars", 0) < stats["code_chars"] * 0.7:
        problems.append(
            f"代码内容 {pre_state.get('codeChars')}/{stats['code_chars']} 字"
        )
    if pre_state.get("imageCards", 0) < stats["images"] * 0.8:
        problems.append(f"图片 {pre_state.get('imageCards')}/{stats['images']}")
    # 表格可能渲染成原生 <table>，也可能转成 data-card-key="table" 卡片，两者都算
    tables_found = pre_state.get("tables", 0) + pre_state.get("cardTypes", {}).get("table", 0)
    if tables_found < stats["tables"] * 0.8:
        problems.append(f"表格 {tables_found}/{stats['tables']}")
    # innerText 可能受 CodeMirror 虚拟渲染影响，只作提示不作闸门
    if pre_state.get("textLen", 0) < stats["chars"] * 0.5:
        print(f"  [提示] innerText 偏短 {pre_state.get('textLen')}/{stats['chars']}，"
              "以代码卡片内容为准", flush=True)
    if problems:
        (out_dir / "pre_publish_state.json").write_text(
            json.dumps(pre_state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        raise SyncError("格式校验未通过，已中止发布（内容仍在编辑器）: " + "; ".join(problems))

    result = {"id": pid, "title": art["title"], "title_used": used_title,
              "source": art["source"], "expected": stats,
              "pre_publish": pre_state, "status": "draft"}

    if args.draft:
        print("  [草稿模式] 内容已填入，未点发布。")
    else:
        pub = await publish_flow(page)
        result.update(pub)
        await page.screenshot(path=str(out_dir / "03_published.png"))
        if pub.get("blog_id"):
            post = await verify_published(page, pub["blog_id"])
            result["post_publish"] = post
            print(f"  发布后读回: {json.dumps(post, ensure_ascii=False)}", flush=True)
            post_tables = post.get("tables", 0) + post.get("cardTypes", {}).get("table", 0)
            if post.get("codeCards", 0) < stats["code_blocks"] * 0.8 or (
                stats.get("code_chars")
                and post.get("codeChars", 0) < stats["code_chars"] * 0.7
            ) or post_tables < stats["tables"] * 0.8:
                result["warning"] = "发布后代码块/表格数量或内容偏低，请人工复核"
            result["public_url"] = pub.get("public_url") or (
                f"https://blog.51cto.com/u_13773780/{pub['blog_id']}"
            )

    result["time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (out_dir / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  报告: {out_dir / 'report.json'}", flush=True)
    return result


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
async def run(args) -> int:
    step("1/4 抓取并清理文章（专用 51CTO 清理器）")
    articles = [prepare_article(u, getattr(args, "title", None)) for u in args.urls]
    for a in articles:
        s = a["stats"]
        print(
            f"  [{a['id']}] {a['title'][:46]} | {s['chars']}字 "
            f"{s['code_blocks']}码块 {s['images']}图 {s['tables']}表 语言={s['languages']}",
            flush=True,
        )

    if args.update and len(articles) > 1:
        raise SyncError("--update 只支持单篇文章")

    step("2/4 启动浏览器（复用 browser_data 登录态）")
    cfg = yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    # 应急入口：browser_data 被其它进程锁死时，可用 CTO51_PROFILE 指向一份独立副本
    alt_profile = os.environ.get("CTO51_PROFILE", "").strip()
    if alt_profile:
        cfg.setdefault("browser", {})["data_dir"] = alt_profile
        print(f"  使用独立 profile: {alt_profile}", flush=True)
    bm = BrowserManager(cfg)
    await bm.init_browser()
    try:
        await bm._context.grant_permissions(
            ["clipboard-read", "clipboard-write"], origin="https://blog.51cto.com"
        )
    except Exception:
        pass
    page = await bm._context.new_page()
    page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
    results = []
    try:
        step("3/4 逐篇发布")
        for art in articles:
            try:
                results.append(await publish_one(page, art, args, True))
            except SyncError as exc:
                print(f"  [{art['id']}] 失败: {exc}", flush=True)
                results.append({"id": art["id"], "status": "failed", "error": str(exc)})

        step("4/4 汇总")
        (OUT / "batch_report.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for r in results:
            print(f"  [{r['id']}] {r['status']} {r.get('public_url','')} {r.get('error','')}")
        if args.keep_open:
            print("浏览器保持打开。", flush=True)
            await asyncio.Event().wait()
        return 0 if all(r["status"] not in ("failed",) for r in results) else 1
    finally:
        if not args.keep_open:
            await bm.close_browser()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="博客园文章同步到 51CTO 博客（v2.0 支持多篇）")
    parser.add_argument("urls", nargs="+", help="博客园文章地址（可多个）")
    parser.add_argument("--title", help="覆盖抓取到的标题（超过 100 字会由脚本语义截断）")
    parser.add_argument("--probe", action="store_true", help="只探测页面 DOM，不发布")
    parser.add_argument("--draft", action="store_true", help="只填内容，不点发布")
    parser.add_argument("--mode", choices=["html", "markdown"], default="html",
                        help="保留兼容；实测 markdown 粘贴不被解析，请始终用 html")
    parser.add_argument("--update", default="", help="更新已发布文章的 blog_id，而非新建")
    parser.add_argument("--login-wait", type=int, default=600, help="等待手动登录秒数")
    parser.add_argument("--keep-open", action="store_true", help="结束后保持浏览器打开")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(args))
    except SyncError as exc:
        print(f"\n[失败] {exc}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
