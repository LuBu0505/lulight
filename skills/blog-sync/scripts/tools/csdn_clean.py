"""博客园 HTML → CSDN 富文本编辑器 HTML 格式引擎。

CSDN 创作中心写作页正文是 CKEditor 富文本（iframe `.cke_wysiwyg_frame`），
所以不做 Markdown 转换，而是把博客园正文收敛成干净的语义 HTML，通过
ClipboardEvent 粘贴进编辑器：

- 标题：h1 → h2，h5/h6 → h4（文章标题由 #txtTitle 提供，正文从 h2 起）
- 代码块：<pre> 内只保留纯文本，避免博客园的行号插件/高亮 span 被带进来
- 表格：去掉单元格里的 <p> 包裹，保留 th/td 结构（CKEditor 会渲染成带边框表格）
- 图片：src 取 data-src / data-original 回退，alt 补全；粘贴时 CSDN 会自动转存到
  i-blog.csdnimg.cn（走 bizapi.csdn.net 的外部图片存储接口）
- 其余属性（style/class/id）全部剥离，防止脏样式污染编辑器

用法:
    from csdn_clean import clean
    html, stats = clean(body_html)
"""

from __future__ import annotations

import html as html_lib
import re
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

HEADING_MAP = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4"}
DROP_TAGS = {"script", "style", "iframe", "svg", "noscript", "form", "button", "input"}
KEEP_TAGS = {
    "p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "strong", "b", "em", "i",
    "code", "pre", "a", "hr", "img", "table", "thead", "tbody", "tr", "th", "td",
    "br", "del", "s", "sup", "sub",
}


def _stats() -> dict:
    return {
        "headings": 0, "code_blocks": 0, "code_chars": 0, "inline_code": 0,
        "tables": 0, "images": 0, "links": 0, "lists": 0, "hr": 0,
        "text_chars": 0,
    }


def clean(body_html: str, base_url: str | None = None) -> tuple[str, dict]:
    stats = _stats()
    soup = BeautifulSoup(body_html, "html.parser")

    for t in soup.find_all(DROP_TAGS):
        t.decompose()

    # 标题层级
    for tag, new in HEADING_MAP.items():
        for node in soup.find_all(tag):
            node.name = new

    # 代码块：只留纯文本（博客园常插行号、高亮 span）
    for pre in soup.find_all("pre"):
        code = pre.get_text()
        code = code.replace("\xa0", " ").rstrip("\n")
        pre.clear()
        pre.append(code)
        stats["code_blocks"] += 1
        stats["code_chars"] += len(code)

    # 表格单元格去掉块级包裹，避免 CKEditor 里 td>p 产生额外空行
    for cell in soup.find_all(["td", "th"]):
        text = cell.get_text(" ", strip=True)
        cell.clear()
        cell.append(text)
    stats["tables"] = len(soup.find_all("table"))

    # 图片与链接
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        if not src or src.startswith("data:"):
            img.decompose()
            continue
        if base_url and src.startswith("//"):
            src = "https:" + src
        elif base_url and src.startswith("/"):
            src = base_url.rstrip("/") + src
        img.attrs = {"src": src, "alt": (img.get("alt") or "image").strip() or "image"}
        stats["images"] += 1

    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "#")):
            a.unwrap()
            continue
        a.attrs = {"href": href}
        stats["links"] += 1

    # 剥离所有剩余属性（表格保留 class 让 CKEditor 显示边框；img/a 保留关键属性）
    for node in soup.find_all(True):
        name = node.name.lower()
        if name not in KEEP_TAGS:
            node.unwrap()
            continue
        if name == "table":
            node.attrs = {"class": "cke_show_border"}
        elif name == "img":
            node.attrs = {"src": node.get("src", ""), "alt": node.get("alt", "image")}
        elif name == "a":
            node.attrs = {"href": node.get("href", "")}
        else:
            node.attrs = {}

    # 统计剩余项
    stats["headings"] = len(soup.find_all(["h2", "h3", "h4"]))
    stats["inline_code"] = len(soup.find_all("code"))
    stats["lists"] = len(soup.find_all(["ul", "ol"]))
    stats["hr"] = len(soup.find_all("hr"))

    out = str(soup)
    # 清理空段落与连续空行
    out = re.sub(r"<p>\s*(?:&nbsp;|\s)*</p>", "", out)
    out = re.sub(r"\n{2,}", "\n", out)
    out = out.strip()

    text = re.sub(r"<[^>]+>", "", out)
    text = html_lib.unescape(text).replace("\xa0", " ")
    stats["text_chars"] = len(re.sub(r"\s+", "", text))
    return out, stats


def main() -> None:
    import sys

    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("outputs/_tmp_csdn_body.html")
    raw = src.read_text(encoding="utf-8")
    out, stats = clean(raw)
    print(out[:1200])
    print("STATS=", stats, "| HTML_LEN=", len(out))


if __name__ == "__main__":
    main()
