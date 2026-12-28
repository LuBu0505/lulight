"""博客园文章 → 微信公众号图文发布器（v1.0）。

复用 Playwright 持久化 profile 的登录态；未登录时打开可见浏览器展示二维码，等待人工扫码后自动继续。
编辑器是新版 ProseMirror（不是 UEditor iframe）：

  标题  div.ProseMirror[data-placeholder="请在这里输入标题"]  -> 自动同步隐藏 textarea#title
  正文  第二个 div.ProseMirror（含 .editor_content_placeholder）-> paste text/html
  图片  外链图粘贴后微信自动转存到 mmbiz.qlogo.cn 图床（无需手动上传）
  封面  span.js_share_type_none_image -> a.js_selectCoverFromContent -> li.appmsg_content_img_item
        -> 下一步 -> .cover-edit-dialog「确认」
  发表  #js_send button.mass_send

用法:
    python tools/wechat_sync.py <博客园URL>                  # 正式发表
    python tools/wechat_sync.py <URL> --fill-only            # 只填写+截图，不发表
    python tools/wechat_sync.py <URL> --title "自定义标题"   # 覆盖标题
    python tools/wechat_sync.py <URL> --author "编码者卢布"  # 作者（微信上限 8 字）
    python tools/wechat_sync.py <URL> --digest "摘要"        # 摘要（微信上限 120 字）
    python tools/wechat_sync.py <URL> --force                # 忽略已发表账本
    python tools/wechat_sync.py <URL> --editor-url <URL>     # 覆盖写作页 URL

环境变量:
    WECHAT_PROFILE   覆盖默认 browser_data_wechat（profile 被占用时指向副本）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from _blogsync_input import canonical_for  # noqa: E402
from fetch_cnblogs import article_id, extract_body, extract_title, fetch, sanitize  # noqa: E402
from wechat_clean import CODE_BOX_MARK, RESET_P, clean, fit_title, html_to_text, img_urls  # noqa: E402

DEFAULT_PROFILE = str(ROOT / "browser_data_wechat")
EDITOR_URL_FILE = ROOT / "outputs" / "wechat" / "editor_url.json"
LOGIN_MARKERS = ("bizlogin", "loginpage", "startlogin", "/cgi-bin/login", "action=login")

TITLE_PM_SEL = 'div.ProseMirror[data-placeholder="请在这里输入标题"]'
IMG_HOST_RE = re.compile(r"mmbiz|qpic|qlogo|wx_fmt", re.I)

READ_STATE_JS = r"""() => {
    const pms = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const body = pms.find(e => e.querySelector('.editor_content_placeholder')) || pms[1] || pms[0];
    const titlePm = pms.find(e => (e.getAttribute('data-placeholder') || '').includes('标题'));
    const area = document.querySelector('#js_cover_area') || document.querySelector('.setting-group__cover');
    const preview = document.querySelector('.select-cover__preview');
    const imgs = body ? [...body.querySelectorAll('img')] : [];
    const t = document.body ? document.body.innerText : '';
    const btn = document.querySelector('#js_send button.mass_send');
    return {
        url: location.href,
        titleTextarea: (document.querySelector('textarea#title') || {}).value || '',
        titlePmText: titlePm ? (titlePm.textContent || '') : '',
        author: (document.querySelector('input#author') || {}).value || '',
        digest: (document.querySelector('textarea#js_description') || {}).value || '',
        bodyTextLen: body ? (body.textContent || '').length : 0,
        bodyHtmlLen: body ? (body.innerHTML || '').length : 0,
        bodyImages: imgs.map(i => i.getAttribute('src')),
        bodyImageCount: imgs.filter(i => i.getAttribute('src')).length,
        counter: (t.match(/\d+\/64/) || [''])[0],
        bodyCount: (t.match(/正文字数\s*\d+/) || [''])[0],
        coverPreviewVisible: preview ? getComputedStyle(preview).display !== 'none' : false,
        coverHasMmbiz: /mmbiz|qpic|qlogo/.test(area ? area.innerHTML : ''),
        publishDisabled: btn ? !!btn.disabled : null,
        bodyTail: t.slice(-600),
    };
}"""

PASTE_JS = r"""([idx, html]) => {
    const els = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const el = els[idx];
    if (!el) throw new Error('body ProseMirror not found at index ' + idx);
    el.focus();
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const dt = new DataTransfer();
    dt.setData('text/html', html);
    dt.setData('text/plain', doc.body.textContent || '');
    el.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: dt}));
}"""

BODY_INDEX_JS = r"""() => {
    const els = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const i = els.findIndex(e => e.querySelector('.editor_content_placeholder'));
    return i >= 0 ? i : (els.length > 1 ? 1 : 0);
}"""

# 分段粘贴后修复光标（2026-12-24 修复代码块样式不收敛的关键）：
# 旧实现沿用粘贴后的选区 sel.getRangeAt(0).cloneRange().collapse(false)，光标会停在刚粘贴的
# 代码框内部最后一行 <p>，导致下一段正文被插进代码框。此处显式把选区重建到整个正文编辑器末尾，
# 并在末尾仍是代码块容器时插入一个「样式收敛锚点」普通段落，保证下一段从代码框外开始。
ENSURE_END_JS = r"""([idx, anchorHtml, mark]) => {
    const els = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const el = els[idx];
    if (!el) return 'no-body';
    const isBox = (n) => {
        if (!n || n.nodeType !== 1) return false;
        if ((n.getAttribute('style') || '').includes(mark)) return true;
        return [...n.querySelectorAll('[style]')].some(x => (x.getAttribute('style') || '').includes(mark));
    };
    let added = 0;
    let last = el.lastElementChild;
    if (last && isBox(last)) {
        const t = document.createElement('div');
        t.innerHTML = anchorHtml;
        const p = t.firstElementChild;
        if (p) { last.after(p); last = p; added = 1; }
    }
    el.focus();
    const sel = window.getSelection();
    if (!sel) return 'no-selection';
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);
    return 'anchor=' + added;
}"""

# 发布前校验：代码框内不得出现正文块级内容（h1-h6/table/ul/ol/blockquote/img）。
# 这是「代码之后的正文被包进代码里」的程序化判据，命中即终止发表，绝不发坏格式文章。
CODE_LEAK_JS = r"""(mark) => {
    const pms = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
    const b = pms.find(e => e.querySelector('.editor_content_placeholder')) || pms[1] || pms[0];
    if (!b) return {ok: false, boxes: 0, leaks: ['no-body'], warnings: []};
    const boxes = [...b.querySelectorAll('[style]')]
        .filter(x => (x.getAttribute('style') || '').includes(mark));
    const leaks = [], warnings = [];
    for (const box of boxes) {
        for (const c of box.children) {
            if (c.nodeType !== 1) continue;
            const tag = c.tagName.toLowerCase();
            const txt = (c.textContent || '').trim().slice(0, 40);
            if (/^(h[1-6]|table|ul|ol|blockquote|img|section|div)$/.test(tag)) {
                leaks.push('<' + tag + '> ' + txt);
            } else if (tag === 'p' && !/monospace|Courier|Consolas/.test(c.getAttribute('style') || '')) {
                warnings.push('<p> ' + txt);
            }
        }
    }
    return {ok: leaks.length === 0, boxes: boxes.length,
            leaks: leaks.slice(0, 10), leakCount: leaks.length,
            warnings: warnings.slice(0, 6), warningCount: warnings.length};
}"""


# --------------------------------------------------------------------------
# 文章准备
# --------------------------------------------------------------------------
def prepare(url: str, title_override: str | None, out_root: Path) -> dict:
    canon = canonical_for(url)
    if canon:
        title = title_override or canon.get("title", "")
        body_html = canon["body_html"]
    else:
        page_html = fetch(url)
        title = title_override or extract_title(page_html)
        body_html = sanitize(extract_body(page_html), url)

    title_used = fit_title(title)
    if title_used != title.strip():
        print(f"  [标题] 微信 64 字上限，语义截断为 {len(title_used)} 字: {title_used}", flush=True)

    wechat_html = clean(body_html, url)
    expected_text = html_to_text(wechat_html)
    originals = img_urls(wechat_html)

    aid = article_id(url)
    out = out_root / aid
    out.mkdir(parents=True, exist_ok=True)
    (out / "article_wechat.html").write_text(wechat_html, encoding="utf-8")
    (out / "source.json").write_text(
        json.dumps({
            "title": title, "title_used": title_used, "source": url,
            "chars": len(expected_text), "images": len(originals),
            "gif_replaced": wechat_html.count("【动图】"),
            "tables": wechat_html.count("<table"),
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "aid": aid, "title": title, "title_used": title_used,
        "body_html": wechat_html, "expected_len": len(expected_text),
        "images": originals, "out": out,
    }


def load_ledger(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


# --------------------------------------------------------------------------
# URL / 登录
# --------------------------------------------------------------------------
def token_of(url: str) -> str:
    return (parse_qs(urlparse(url).query).get("token") or [""])[0]


def build_editor_url(base: str, token: str = "") -> str:
    p = urlparse(base)
    q = {k: v for k, v in parse_qs(p.query).items() if k != "timestamp"}
    if token:
        q["token"] = [token]
    return urlunparse(p._replace(query=urlencode(q, doseq=True)))


def default_editor_url() -> str:
    if EDITOR_URL_FILE.exists():
        data = json.loads(EDITOR_URL_FILE.read_text(encoding="utf-8"))
        if data.get("editor_url"):
            return build_editor_url(data["editor_url"])
    raise RuntimeError(
        "未找到 outputs/wechat/editor_url.json。请先运行 wechat_probe.py 完成扫码登录，"
        "或用 --editor-url 传入微信公众号图文编辑器 URL。"
    )


def is_login_page(page) -> bool:
    url = page.url or ""
    if any(m in url for m in LOGIN_MARKERS):
        return True
    try:
        return page.evaluate(
            """() => /扫码登录|微信扫一扫|扫描二维码登录|登录微信公众平台|请重新登录|请重新登陆/
                .test((document.body ? document.body.innerText : '').slice(0, 800))"""
        )
    except Exception:
        return False


def wait_login(page, seconds: int, out: Path) -> bool:
    if not is_login_page(page):
        return True
    try:
        page.screenshot(path=str(out / "login_qr.png"), full_page=True)
        print(f"QR_SCREENSHOT: {out / 'login_qr.png'}", flush=True)
    except Exception as exc:
        print(f"  [二维码截图失败] {exc}", flush=True)
    print("NOT_LOGGED_IN：请在浏览器窗口中用微信扫码登录公众号后台。", flush=True)
    print(f"最长等待 {seconds} 秒，登录成功后自动继续。", flush=True)
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(3000)
        waited += 3
        try:
            if not is_login_page(page):
                print(f"LOGIN_OK after {waited}s, url={page.url[:150]}", flush=True)
                page.wait_for_timeout(4000)
                return True
        except Exception:
            pass
        if waited % 30 == 0:
            print(f"  等待扫码中... {waited}/{seconds}s", flush=True)
    return False


# --------------------------------------------------------------------------
# 页面交互
# --------------------------------------------------------------------------
def fill_title(page, title: str) -> None:
    pm = page.locator(TITLE_PM_SEL)
    pm.click(timeout=12000)
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(title)
    page.wait_for_timeout(1500)


def fill_optional(page, author: str, digest: str) -> None:
    if author:
        try:
            page.locator("input#author").fill(author[:8], timeout=8000)
            page.wait_for_timeout(300)
        except Exception as exc:
            print(f"  [作者填写失败] {exc}", flush=True)
    if digest:
        try:
            page.locator("textarea#js_description").fill(digest[:120], timeout=8000)
            page.wait_for_timeout(300)
        except Exception as exc:
            print(f"  [摘要填写失败] {exc}", flush=True)


RESET_ANCHOR_HTML = f'<p style="{RESET_P}">&nbsp;</p>'


def _ends_with_code_box(chunk: str) -> bool:
    """判断片段最后一个顶层块是否为代码块容器（含 style 标记）。"""
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(chunk, "lxml")
        kids = [c for c in (soup.body or soup).children if getattr(c, "name", None)]
        if not kids:
            return False
        last = kids[-1]
        if CODE_BOX_MARK in (last.get("style", "") or ""):
            return True
        return any(CODE_BOX_MARK in (c.get("style", "") or "") for c in last.find_all(True))
    except Exception:
        return CODE_BOX_MARK in chunk[-800:]


def paste_body(page, body_html: str) -> dict:
    idx = page.evaluate(BODY_INDEX_JS)
    # 微信 ProseMirror 对带长内联 style 的 <table> 粘贴会整段丢弃（只剩占位符）。
    # 去掉表格及其单元格的 style 后再粘贴，表格结构保留，微信自动套用样式。
    body_html = re.sub(
        r"(<(?:table|thead|tbody|tr|th|td)\b[^>]*?)\s+style=\"[^\"]*\"",
        r"\1",
        body_html,
        flags=re.I,
    )
    chunks = split_html_chunks(body_html, max_len=2500)
    # 以代码块结尾的片段追加收敛锚点，避免下一段粘贴时从代码框内部开始
    chunks = [c + (RESET_ANCHOR_HTML if _ends_with_code_box(c) else "") for c in chunks]
    if len(chunks) <= 1:
        page.evaluate(PASTE_JS, [idx, body_html])
        page.wait_for_timeout(2500)
    else:
        print(f"  [分段粘贴] HTML {len(body_html)} 字符拆为 {len(chunks)} 段", flush=True)
        for i, chunk in enumerate(chunks, 1):
            page.evaluate(PASTE_JS, [idx, chunk])
            page.wait_for_timeout(800)
            # 关键修复：显式重建选区到正文编辑器末尾；若末尾仍是代码框，先插收敛锚点。
            # 不能沿用粘贴后的选区（会停在代码框内最后一行，导致后续正文被包进代码里）。
            page.evaluate(ENSURE_END_JS, [idx, RESET_ANCHOR_HTML, CODE_BOX_MARK])
        page.wait_for_timeout(2000)
    # 代码块样式收敛的程序化校验
    leak = page.evaluate(CODE_LEAK_JS, CODE_BOX_MARK)
    print(f"  [代码收敛校验] boxes={leak['boxes']} leaks={leak['leakCount']} "
          f"warnings={leak['warningCount']} ok={leak['ok']}", flush=True)
    if not leak["ok"]:
        print(f"  [代码收敛校验] 泄漏内容: {leak['leaks']}", flush=True)
    return {"chunks": len(chunks), "code_leak": leak}


def split_html_chunks(html: str, max_len: int = 8000) -> list[str]:
    """按顶层块级元素把 HTML 拆成不超过 max_len 的片段，不切开标签。"""
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html, "lxml")
        body = soup.body if soup.body else soup
        # 只有一个最外层 section 包裹时，取其内部子元素作为拆分单元
        kids = [c for c in body.children if getattr(c, "name", None)]
        if len(kids) == 1 and kids[0].name in ("section", "div"):
            kids = [c for c in kids[0].children if getattr(c, "name", None)]
        items = [str(k) for k in kids]
    except Exception:
        items = []
    if not items:
        return [html]
    chunks: list[str] = []
    cur = ""
    for item in items:
        if cur and len(cur) + len(item) > max_len:
            chunks.append(cur)
            cur = ""
        cur += item
        if len(cur) >= max_len:
            chunks.append(cur)
            cur = ""
    if cur:
        chunks.append(cur)
    return chunks or [html]


def wait_image_transfer(page, expected: int, seconds: int) -> dict:
    """等待微信把博客园外链图自动转存到 mmbiz 图床。"""
    deadline = time.time() + seconds
    state: dict = {"srcs": [], "external": [], "ok": False, "waited": 0}
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        state["waited"] = int(seconds - (deadline - time.time()))
        srcs = page.evaluate(
            """() => {
                const pms = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"]')];
                const b = pms.find(e => e.querySelector('.editor_content_placeholder')) || pms[1] || pms[0];
                return b ? [...b.querySelectorAll('img')].map(i => i.getAttribute('src')) : [];
            }"""
        )
        real = [s for s in srcs if s]
        external = [s for s in real if not IMG_HOST_RE.search(s)]
        state["srcs"] = real
        state["external"] = external
        if len(real) >= expected and not external:
            state["ok"] = True
            break
    return state


def dom_click(page, js: str, arg=None):
    return page.evaluate(js, arg) if arg is not None else page.evaluate(js)


def set_cover_from_content(page) -> dict:
    """封面：从正文选择 → 选图 → 下一步 → 裁剪页确认。返回处理结果。"""
    result: dict = {"method": "from_content", "steps": []}
    # 1) 真实鼠标点击展开封面下拉菜单（DOM .click() 不触发）
    try:
        page.locator("span.js_share_type_none_image").click(timeout=12000)
        result["steps"].append("menu_clicked")
    except Exception as exc:
        result["error"] = f"menu_click: {exc}"
        return result
    page.wait_for_timeout(1800)

    # 2) 立即 DOM click 可见的「从正文选择」（不要在此间截图，full_page 滚动会收起 hover 菜单）
    clicked = dom_click(page, """() => {
        const as = [...document.querySelectorAll('a.js_selectCoverFromContent')];
        const a = as.find(el => {
            const r = el.getBoundingClientRect();
            const s = getComputedStyle(el);
            return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
        });
        if (!a) return false;
        a.click();
        return true;
    }""")
    result["steps"].append(f"from_content={clicked}")
    if not clicked:
        result["error"] = "from_content_not_clickable"
        return result
    page.wait_for_timeout(2500)

    # 3) 选中弹窗里的正文图片缩略图（li.appmsg_content_img_item，背景图而非 <img>）
    try:
        page.locator("li.appmsg_content_img_item").first.click(timeout=8000)
        result["steps"].append("item_clicked")
    except Exception:
        picked = dom_click(page, """() => {
            const el = document.querySelector('li.appmsg_content_img_item span.appmsg_content_img')
                || document.querySelector('li.appmsg_content_img_item');
            if (!el) return false;
            el.click();
            return true;
        }""")
        result["steps"].append(f"item_dom_click={picked}")
    page.wait_for_timeout(1200)

    # 4) 「下一步」（选中图片后才解除 disabled）
    nxt = dom_click(page, """() => {
        const b = [...document.querySelectorAll('.weui-desktop-dialog__ft button')]
            .find(x => /下一步/.test(x.innerText || ''));
        if (!b) return 'missing';
        if (b.classList.contains('weui-desktop-btn_disabled')) return 'disabled';
        b.click();
        return 'clicked';
    }""")
    result["steps"].append(f"next={nxt}")
    result["next_state"] = nxt
    if nxt != "clicked":
        result["error"] = f"next_{nxt}"
        return result
    page.wait_for_timeout(3200)

    # 5) 裁剪页「编辑封面」→「确认」
    confirm = dom_click(page, """() => {
        const scope = document.querySelector('.cover-edit-dialog') || document;
        const bs = [...scope.querySelectorAll('button')].filter(b => {
            const r = b.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && (b.innerText || '').trim() === '确认';
        });
        if (!bs.length) return false;
        bs[bs.length - 1].click();
        return true;
    }""")
    result["steps"].append(f"confirm={confirm}")
    page.wait_for_timeout(2800)

    st = page.evaluate(READ_STATE_JS)
    result["cover_preview_visible"] = st["coverPreviewVisible"]
    result["cover_has_mmbiz"] = st["coverHasMmbiz"]
    result["ok"] = bool(st["coverPreviewVisible"] or st["coverHasMmbiz"])
    return result


def set_cover_ai(page) -> dict:
    """兜底：无正文图时用「一键生成封面」。"""
    result: dict = {"method": "ai_generate", "steps": []}
    try:
        page.locator("span.js_share_type_none_image").click(timeout=10000)
        page.wait_for_timeout(1500)
        clicked = dom_click(page, """() => {
            const as = [...document.querySelectorAll('a.js_aiImage')];
            const a = as.find(el => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            });
            if (!a) return false;
            a.click();
            return true;
        }""")
        result["steps"].append(f"ai_click={clicked}")
        page.wait_for_timeout(5000)
        # 可能出现生成结果确认弹窗
        dom_click(page, """() => {
            const labels = ['使用', '确认', '确定', '完成'];
            for (const L of labels) {
                const b = [...document.querySelectorAll('.weui-desktop-dialog button')]
                    .find(x => (x.innerText || '').trim() === L && x.getBoundingClientRect().width > 0);
                if (b) { b.click(); return L; }
            }
            return '';
        }""")
        page.wait_for_timeout(3000)
        st = page.evaluate(READ_STATE_JS)
        result["ok"] = bool(st["coverPreviewVisible"] or st["coverHasMmbiz"])
    except Exception as exc:
        result["error"] = str(exc)
        result["ok"] = False
    return result


# --------------------------------------------------------------------------
# 发表
# --------------------------------------------------------------------------
def handle_publish_dialogs(page, seconds: int) -> list[str]:
    """处理发表后的确认弹窗 / 管理员扫码验证，返回动作列表。"""
    actions: list[str] = []
    deadline = time.time() + seconds
    warned_scan = False
    warned_banner = False
    while time.time() < deadline:
        page.wait_for_timeout(1500)
        info = page.evaluate("""() => {
            const ds = [...document.querySelectorAll('.weui-desktop-dialog, .weui-desktop-dialog__wrp')]
                .filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });
            const texts = ds.map(d => (d.innerText || '').slice(0, 260));
            const t = document.body ? document.body.innerText.slice(-1200) : '';
            return {texts, tail: t};
        }""")
        texts = " | ".join(info["texts"])
        if re.search(r"扫码|管理员|安全验证", texts) and not warned_scan:
            print("VERIFY_REQUIRED：页面出现扫码/管理员验证提示，请在浏览器窗口中完成验证。", flush=True)
            actions.append("verify_required")
            warned_scan = True
        # 出现「微信验证」二维码弹窗时，必须管理员/运营者人工扫码，
        # 停止点击任何按钮，避免误点取消或重复触发发表。
        if re.search(r"微信验证|扫码后.*管理员|请联系管理员", texts + " " + info["tail"]):
            if not warned_banner:
                warned_banner = True
                try:
                    page.evaluate("""() => {
                        if (document.getElementById('__blogsync_banner')) return;
                        const d = document.createElement('div');
                        d.id = '__blogsync_banner';
                        d.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;'
                            + 'background:#d32f2f;color:#fff;font:20px/1.6 sans-serif;'
                            + 'padding:16px 24px;text-align:center;box-shadow:0 2px 14px rgba(0,0,0,.45)';
                        d.innerHTML = '⚠️ 需要您手动操作：请用管理员微信扫描页面上的【微信验证】二维码完成验证。'
                            + '<br>浏览器窗口会一直保持打开，发表成功后脚本自动继续。';
                        document.body.appendChild(d);
                    }""")
                except Exception:
                    pass
            actions.append("waiting_manual_scan")
            continue
        clicked = page.evaluate("""() => {
            const labels = ['确认发表', '确定发表', '继续发表', '确定', '确认', '发表'];
            for (const L of labels) {
                const bs = [...document.querySelectorAll('.weui-desktop-dialog button, button')]
                    .filter(b => {
                        const r = b.getBoundingClientRect();
                        return r.width > 0 && r.height > 0 && (b.innerText || '').trim() === L;
                    });
                if (bs.length) { bs[bs.length - 1].click(); return L; }
            }
            return '';
        }""")
        if clicked:
            actions.append(f"clicked:{clicked}")
            page.wait_for_timeout(1800)
        tail = info["tail"]
        # 「已发表」是发表记录页的菜单文案，不能当成功信号（会让停在编辑页的草稿被误判为已发表）
        if re.search(r"发表成功|发布成功", tail) or "appmsgpublish" in (page.url or "") \
                or "sub=list" in (page.url or ""):
            actions.append("success_detected")
            break
        if not info["texts"] and not clicked:
            # 无可见弹窗且没有可点按钮，交给 wait_published 判定
            break
    return actions


def wait_published(page, timeout: int = 120) -> tuple[bool, str]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        try:
            url = page.url or ""
            text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(-1500)")
            if re.search(r"发表成功|发布成功", text):
                return True, url
            if "appmsgpublish" in url or "sub=list" in url:
                return True, url
        except Exception:
            pass
    return False, page.url or ""


def find_article_link(page, title: str) -> str:
    """发表成功后尝试从列表页提取文章链接。"""
    try:
        return page.evaluate(
            """(title) => {
                const key = title.slice(0, 14);
                const as = [...document.querySelectorAll('a[href]')];
                const hit = as.find(a => (a.innerText || '').includes(key) && /\\/s\\?|mp\\.weixin\\.qq\\.com\\/s/.test(a.href));
                return hit ? hit.href : '';
            }""",
            title,
        )
    except Exception:
        return ""


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--title", help="覆盖抓取标题（微信上限 64 字）")
    ap.add_argument("--author", default="", help="作者（微信上限 8 字，默认留空）")
    ap.add_argument("--digest", default="", help="摘要（微信上限 120 字，默认留空由微信自动抓取）")
    ap.add_argument("--editor-url", default="", help="覆盖微信公众号写作页 URL")
    ap.add_argument("--profile", default=os.environ.get("WECHAT_PROFILE", DEFAULT_PROFILE))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "wechat"))
    ap.add_argument("--fill-only", action="store_true", help="只填写+截图，不点发表")
    ap.add_argument("--force", action="store_true", help="忽略已发表账本")
    ap.add_argument("--no-cover", action="store_true", help="跳过自动设置封面（调试用）")
    ap.add_argument("--login-wait", type=int, default=900)
    ap.add_argument("--wait-img", type=int, default=30, help="等待外链图自动转存的最长秒数")
    ap.add_argument("--publish-timeout", type=int, default=120)
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    data = prepare(args.url, args.title, Path(args.out))
    out: Path = data["out"]
    print(f"TITLE: {data['title_used']} ({len(data['title_used'])} 字)", flush=True)
    print(f"BODY: {data['expected_len']} 字, 图片 {len(data['images'])} 张", flush=True)

    ledger_path = Path(args.out).resolve() / "published.json"
    ledger = load_ledger(ledger_path)
    if not args.force and not args.fill_only and data["aid"] in ledger:
        print(f"SKIP: 文章 {data['aid']} 已在账本中（{ledger[data['aid']].get('url', '')}），--force 可强制重发。", flush=True)
        return 0

    editor_url = build_editor_url(args.editor_url or default_editor_url())
    report: dict = {
        "source": args.url, "title": data["title"], "title_used": data["title_used"],
        "editor_url": editor_url, "profile": args.profile,
        "mode": "fill-only" if args.fill_only else "publish",
        "author": args.author[:8], "digest": args.digest[:120],
        "images_expected": len(data["images"]),
    }

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=args.profile, headless=False, locale="zh-CN",
            viewport={"width": 1440, "height": 960},
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text[:300]}") if m.type == "error" else None)
        try:
            print(f"OPEN: {editor_url}", flush=True)
            page.goto(editor_url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(9000)

            if not wait_login(page, args.login_wait, out):
                report["status"] = "login_timeout"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 未检测到登录完成，终止。", flush=True)
                return 2

            # 登录后常跳到 home 首页：用最新 token 重开写作页
            token = token_of(page.url) or token_of(editor_url)
            reopen = build_editor_url(editor_url, token)
            if "appmsg" not in (page.url or ""):
                print(f"REOPEN_EDITOR: {reopen}", flush=True)
                page.goto(reopen, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(9000)
            report["final_editor_url"] = page.url
            page.screenshot(path=str(out / "01_editor.png"), full_page=True)

            # --- 标题 / 作者 / 摘要 ---
            fill_title(page, data["title_used"])
            fill_optional(page, args.author, args.digest)
            page.wait_for_timeout(800)

            # --- 正文 paste ---
            paste_info = paste_body(page, data["body_html"])
            report["paste"] = paste_info

            # --- 外链图自动转存微信图床 ---
            transfer = {"skipped": True}
            if data["images"]:
                transfer = wait_image_transfer(page, len(data["images"]), args.wait_img)
                print(f"IMAGE_TRANSFER: ok={transfer['ok']} count={len(transfer['srcs'])} "
                      f"external_left={len(transfer['external'])} waited={transfer['waited']}s", flush=True)
            report["image_transfer"] = {
                k: (v[:6] if k == "srcs" else v) for k, v in transfer.items()
            }

            # --- 封面（从正文选择） ---
            if data["images"] and not args.no_cover:
                cover = set_cover_from_content(page)
                if not cover.get("ok"):
                    print("  [封面] 从正文选择未成功，尝试一键生成封面兜底...", flush=True)
                    cover = {"fallback": cover, **set_cover_ai(page)}
                report["cover"] = cover
                print(f"COVER: ok={cover.get('ok')} method={cover.get('method')} "
                      f"steps={cover.get('steps')}", flush=True)
            else:
                report["cover"] = {"skipped": True, "reason": "no_images" if not data["images"] else "--no-cover"}

            # --- 发布前校验闸门 ---
            state = page.evaluate(READ_STATE_JS)
            report["before_publish"] = state
            page.screenshot(path=str(out / "02_filled.png"), full_page=True)
            print(f"STATE: title={state['titleTextarea']!r} bodyLen={state['bodyTextLen']} "
                  f"images={state['bodyImageCount']} cover={state['coverHasMmbiz']} "
                  f"publishDisabled={state['publishDisabled']}", flush=True)

            # 代码块样式收敛闸门（2026-12-24）：代码之后的正文若被包进代码框，绝不发表。
            leak = paste_info.get("code_leak") or {}
            if not leak.get("ok", True):
                report["status"] = "code_style_leak"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FAIL: 代码块样式未收敛，代码框内出现正文块 {leak.get('leaks')}，终止不发表。", flush=True)
                return 9

            if state["titleTextarea"] != data["title_used"]:
                report["status"] = "title_mismatch"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 标题未同步到 textarea#title，终止。", flush=True)
                return 3
            if state["bodyTextLen"] < data["expected_len"] * 0.6:
                report["status"] = "body_too_short"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FAIL: 正文校验未通过（{state['bodyTextLen']} < {int(data['expected_len'] * 0.6)}），终止。", flush=True)
                return 4
            if state["bodyImageCount"] < len(data["images"]):
                report["status"] = "images_missing"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 正文图片数量不足，终止。", flush=True)
                return 5
            if data["images"] and not args.no_cover and not (state["coverHasMmbiz"] or state["coverPreviewVisible"]):
                report["status"] = "cover_failed"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FAIL: 封面未设置成功（微信发表要求封面），终止。", flush=True)
                return 6

            if args.fill_only:
                report["status"] = "filled"
                (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print("FILL_ONLY: 已填写并截图，未发表。", flush=True)
                return 0

            # --- 发表 ---
            page.locator("#js_send button.mass_send").click(timeout=12000)
            # 新版微信号点击「发表」后常直接导航到发表成功页/发表记录，
            # 此时 page.evaluate 会抛 "Execution context was destroyed"，
            # 不能当失败处理，转入 wait_published 判定。
            page.wait_for_timeout(3000)
            try:
                report["dialog_actions"] = handle_publish_dialogs(page, args.publish_timeout)
            except Exception as exc:
                report["dialog_actions"] = [f"navigated_during_dialogs: {str(exc)[:140]}"]
            try:
                page.screenshot(path=str(out / "03_after_publish_click.png"), full_page=True)
            except Exception:
                pass

            ok, final_url = wait_published(page, args.publish_timeout)
            article_link = find_article_link(page, data["title_used"]) if ok else ""
            if ok and not article_link:
                # 发表成功后页面若仍在编辑器，去「发表记录」解析文章公开链接
                try:
                    page.goto(
                        "https://mp.weixin.qq.com/cgi-bin/appmsgpublish"
                        f"?sub=list&begin=0&count=10&token={token}&lang=zh_CN",
                        wait_until="domcontentloaded", timeout=90000,
                    )
                    page.wait_for_timeout(6000)
                    article_link = find_article_link(page, data["title_used"])
                except Exception:
                    article_link = ""
            report["final_url"] = final_url
            report["article_link"] = article_link
            # 仍停在编辑页且无文章直链 → 按 unknown 冻结，绝不写账本（防幂等账本误记导致永远不补发）
            if ok and not article_link and "appmsg_edit" in (final_url or ""):
                ok = False
                print("WARN: 发表后仍停在编辑页且无文章直链，按 unknown 冻结；"
                      "请用 tools/wechat_check.py 只读核对后再决定，禁止直接重发。", flush=True)
            report["status"] = "published" if ok else "unknown"
            report["console_errors"] = errors[:20]
            report["published_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            page.screenshot(path=str(out / "04_final.png"), full_page=True)

            if ok:
                ledger[data["aid"]] = {
                    "title": data["title_used"], "url": article_link or final_url,
                    "source": args.url, "published_at": report["published_at"],
                }
                ledger_path.parent.mkdir(parents=True, exist_ok=True)
                ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"STATUS: {report['status']} URL: {article_link or final_url}", flush=True)
            print(f"REPORT: {out / 'report.json'}", flush=True)
            return 0 if ok else 7
        except Exception as exc:
            report["status"] = "error"
            report["error"] = str(exc)
            try:
                page.screenshot(path=str(out / "99_error.png"), full_page=True)
            except Exception:
                pass
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"ERROR: {exc}", flush=True)
            return 8
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
