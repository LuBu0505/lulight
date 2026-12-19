"""博客园正文 HTML -> 51CTO WuKong 编辑器友好 HTML。

实测依据（2026-11-22 三轮 DOM 探针，见 51cto_skills SKILL.md）：

- 必须粘贴 ``text/html``；纯 Markdown 文本粘贴**完全不解析**（``` 只是字面文本）。
- WuKong 保留 h/p/table/pre/code/blockquote/ol/ul/strong/em/a/img 等原生标签。
- ``<pre><code>`` 会转成 CodeMirror ``data-card-key="codeblock"`` 卡片，内容完整保留。
  **语言标注必须写在 ``<pre class="language-xxx">`` 上**；写在 code 上或 data-language 上均退化为 plain。
- 图片外链自动转存到 s2.51cto.com；PNG 加水印，**GIF 原样保留且不加水印**。
- 博客园图片用 ``data-src`` 懒加载，必须先转成 ``src``，否则整图丢失。
- ``h1`` 被压成 ``h2``，``h2`` 也是 ``h2`` → 层级塌陷；需按文章最小标题级别自适应映射。
"""

from __future__ import annotations

import re
from typing import Dict
from urllib.parse import urljoin

from bs4 import BeautifulSoup, NavigableString

DROP_WITH_CONTENT = {"script", "style", "iframe", "svg", "noscript", "form", "button", "video", "audio"}
HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "img": {"src", "alt"},
    "pre": {"class"},
    "code": set(),
    "table": set(),
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
}


def _abs(url: str, base: str) -> str:
    url = (url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin(base, url)
    return url


def _heading_map(soup: BeautifulSoup) -> Dict[int, int]:
    """按文章实际使用的最小标题级别做自适应映射，避免层级塌陷。

    第一篇（h1 当章节用）: h1->h2, h2->h3, h3->h4
    第二篇（从 h2 起步）: h2->h2, h3->h3
    """
    levels = [int(h.name[1]) for h in soup.find_all(HEADING_TAGS)]
    if not levels:
        return {}
    min_level = min(levels)
    return {
        lvl: min(2 + (lvl - min_level), 4)
        for lvl in set(levels)
    }


def clean(body_html: str, base_url: str = "https://www.cnblogs.com") -> Dict:
    """把博客园 ``#cnblogs_post_body`` 内容转成 51CTO 可粘贴的 HTML。

    Returns:
        dict: html, stats(标题/代码块/图片/GIF/表格/字数)
    """
    soup = BeautifulSoup(body_html, "lxml")
    root = soup.body or soup

    # 1. 整段丢弃的标签
    for tag in list(root.find_all(DROP_WITH_CONTENT)):
        tag.decompose()

    # 2. 图片：data-src/data-original -> src（关键！），去掉其余属性
    for img in list(root.find_all("img")):
        src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
        src = _abs(src, base_url)
        if not src or src.startswith("data:"):
            img.decompose()
            continue
        img.attrs = {"src": src, "alt": img.get("alt") or ""}

    # 3. 链接：绝对化，去掉 nofollow/target 等
    for a in list(root.find_all("a")):
        href = a.get("href") or ""
        if href.startswith(("javascript:", "#")) or not href:
            a.replace_with(NavigableString(a.get_text()))
            continue
        a.attrs = {"href": _abs(href, base_url)}

    # 4. 代码块：纯文本化 + 语言 class 搬到 <pre>
    for pre in list(root.find_all("pre")):
        code = pre.find("code")
        classes = (code.get("class") if code else None) or pre.get("class") or []
        if isinstance(classes, str):
            classes = classes.split()
        lang = ""
        for cls in classes:
            m = re.match(r"^(?:language|lang)-(.+)$", cls)
            if m:
                lang = m.group(1)
                break
        text = pre.get_text()
        text = text.replace("\xa0", " ").replace("\u200b", "")
        new_pre = soup.new_tag("pre")
        if lang:
            new_pre["class"] = f"language-{lang}"
        new_code = soup.new_tag("code")
        new_code.string = text
        new_pre.append(new_code)
        pre.replace_with(new_pre)

    # 5. 标题层级自适应
    hmap = _heading_map(root)
    for h in list(root.find_all(HEADING_TAGS)):
        target = hmap.get(int(h.name[1]))
        if target:
            h.name = f"h{target}"
        h.attrs = {}

    # 6. 展开 div：含块级子元素的直接 unwrap，纯文本的转 p
    blockish = {"p", "h2", "h3", "h4", "ul", "ol", "blockquote", "pre", "table", "img"}
    for div in list(root.find_all("div")):
        if div.find(blockish):
            div.unwrap()
        else:
            div.name = "p"
            div.attrs = {}

    # 7. 清理 <br> 空行、空段落、残留 nbsp
    for br in list(root.find_all("br")):
        br.decompose()
    for p in list(root.find_all(["p", "blockquote"])):
        txt = p.get_text().replace("\xa0", "").replace("\u200b", "").strip()
        if not txt and not p.find(["img", "pre", "code", "table"]):
            p.decompose()

    # 8. 属性白名单：去掉博客园 style/code-line/data-line/dir 等无关属性
    for tag in root.find_all(True):
        allowed = ALLOWED_ATTRS.get(tag.name, set())
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in allowed}

    html = root.decode_contents()
    html = re.sub(r"\n{3,}", "\n\n", html)
    html = html.replace("\xa0", " ").strip()

    # 统计（用于发布后校验）
    check = BeautifulSoup(html, "lxml")
    plain = check.get_text()
    imgs = [i.get("src", "") for i in check.find_all("img")]
    pre_texts = [p.get_text() for p in check.find_all("pre")]
    stats = {
        "chars": len(re.sub(r"\s+", "", plain)),
        "code_chars": sum(len(re.sub(r"\s+", "", t)) for t in pre_texts),
        "headings": len(check.find_all(["h2", "h3", "h4"])),
        "code_blocks": len(check.find_all("pre")),
        "languages": sorted({
            c.replace("language-", "")
            for p in check.find_all("pre")
            for c in (p.get("class") or [])
        }),
        "images": len(imgs),
        "gifs": sum(1 for s in imgs if ".gif" in s.lower()),
        "tables": len(check.find_all("table")),
        "blockquotes": len(check.find_all("blockquote")),
        "inline_code": sum(
            1 for c in check.find_all("code") if not c.find_parent("pre")
        ),
        "links": len(check.find_all("a")),
    }
    return {"html": html, "stats": stats}


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    import fetch_cnblogs

    url = sys.argv[1]
    page = fetch_cnblogs.fetch(url)
    result = clean(fetch_cnblogs.extract_body(page), url)
    print(fetch_cnblogs.extract_title(page))
    print(result["stats"])
    print(result["html"][:800])
