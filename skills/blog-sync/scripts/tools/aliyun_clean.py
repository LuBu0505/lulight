"""博客园 HTML → 阿里云开发者社区 Markdown 格式引擎。

阿里云写作页正文是 Markdown 编辑器（左侧输入、右侧预览），因此要把博客园
的富文本 HTML 无损转成 Markdown：代码块、表格、内联代码、标题、引用、分割线
与链接都要保留。GIF/图片走 Markdown 图床外链。

用法:
    from aliyun_clean import clean
    markdown, stats = clean(html_fragment)
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

# 阿里云编辑器标题层级建议从 h2 开始，h1 压成 h2（文章标题由标题框提供）
HEADING_MAP = {f"h{i}": min(i + 1, 6) if i == 1 else i for i in range(1, 7)}
BLOCK_TAGS = {"p", "div", "section", "article", "blockquote", "ul", "ol", "li",
              "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table", "hr"}
DROP_TAGS = {"script", "style", "iframe", "svg", "noscript", "form"}


class Stats:
    def __init__(self) -> None:
        self.headings = 0
        self.code_blocks = 0
        self.code_chars = 0
        self.inline_code = 0
        self.tables = 0
        self.links = 0
        self.images = 0
        self.hr = 0

    def as_dict(self) -> dict:
        return vars(self)


def _escape_text(text: str) -> str:
    """转义 Markdown 中会误触发格式的字符（保留中文标点）。"""
    text = text.replace("\\", "\\\\")
    text = re.sub(r"([*_`\[\]])", r"\\\1", text)
    return text


def _code_span(text: str, stats: Stats) -> str:
    stats.inline_code += 1
    text = text.replace("\n", " ")
    if "`" not in text:
        return f"`{text}`"
    if "``" not in text:
        return f"`` {text} ``"
    return f"``` {text} ```"


def inline(node: Tag | NavigableString, stats: Stats) -> str:
    """渲染行内节点为 Markdown。"""
    if isinstance(node, NavigableString):
        return _escape_text(str(node))

    tag = node.name.lower() if node.name else ""
    if tag in DROP_TAGS:
        return ""

    children = "".join(inline(c, stats) for c in node.children)

    if tag in ("strong", "b"):
        return f"**{children.strip()}**" if children.strip() else children
    if tag in ("em", "i"):
        return f"*{children.strip()}*" if children.strip() else children
    if tag == "del" or tag == "s":
        return f"~~{children.strip()}~~" if children.strip() else children
    if tag == "code":
        # <code> 在 pre 内部由 pre 分支处理；这里只处理内联代码
        return _code_span(node.get_text(), stats)
    if tag == "a":
        href = node.get("href", "").strip()
        stats.links += 1
        if not href or href.startswith(("javascript:", "#")):
            return children
        return f"[{children or href}]({href})"
    if tag == "img":
        src = (node.get("data-src") or node.get("data-original") or node.get("src") or "").strip()
        if not src or src.startswith("data:"):
            return ""
        stats.images += 1
        return f"![{node.get('alt', '')}]({src})"
    if tag == "br":
        return "  \n"
    if tag in BLOCK_TAGS:
        # 块级标签内部可能有 <p>/<strong> 等，交给块级渲染；行内兜底压平空白
        return re.sub(r"\s+", " ", children).strip()
    return children


def render_table(node: Tag, stats: Stats) -> str:
    rows: list[list[str]] = []
    for tr in node.select("tr"):
        cells = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = inline(cell, stats).replace("|", "\\|")
            text = re.sub(r"\s+", " ", text).strip()
            cells.append(text)
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    stats.tables += 1
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |",
           "| " + " | ".join(["---"] * width) + " |"]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n\n" + "\n".join(out) + "\n\n"


def render_pre(node: Tag, stats: Stats) -> str:
    code_node = node.find("code") or node
    code = code_node.get_text()
    code = html.unescape(code).rstrip("\n")
    lang = ""
    for src in (node, code_node):
        cls = src.get("class") or []
        for c in cls:
            m = re.match(r"(?:language-|brush:|lang-)([\w+-]+)", str(c), re.I)
            if m:
                lang = m.group(1).lower()
                break
        if lang:
            break
    stats.code_blocks += 1
    stats.code_chars += len(code)
    lang = {"csharp": "csharp", "c#": "csharp", "plain": "", "text": ""}.get(lang, lang)
    return "\n\n```" + lang + "\n" + code + "\n```\n\n"


def render_block(node: Tag, stats: Stats, level: int = 0) -> str:
    tag = node.name.lower() if node.name else ""

    if tag in DROP_TAGS:
        return ""
    if tag == "pre":
        return render_pre(node, stats)
    if tag == "table":
        return render_table(node, stats)
    if tag == "hr":
        stats.hr += 1
        return "\n\n---\n\n"
    if tag in HEADING_MAP:
        stats.headings += 1
        text = re.sub(r"\s+", " ", inline(node, stats)).strip()
        text = re.sub(r"^\*\*|\*\*$", "", text)
        return "\n\n" + "#" * HEADING_MAP[tag] + " " + text + "\n\n"
    if tag in ("ul", "ol"):
        ordered = tag == "ol"
        items = []
        for i, li in enumerate(node.find_all(["li"], recursive=False), 1):
            parts = [render_block(c, stats, level + 1) if isinstance(c, Tag) and c.name in BLOCK_TAGS
                     else inline(c, stats) for c in li.children]
            text = "".join(parts)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            prefix = f"{i}. " if ordered else "- "
            items.append(prefix + text.replace("\n", "\n  "))
        return "\n\n" + "\n".join(items) + "\n\n"
    if tag == "blockquote":
        inner = "".join(render_block(c, stats, level + 1) if isinstance(c, Tag)
                        else inline(c, stats) for c in node.children)
        inner = re.sub(r"\n{3,}", "\n\n", inner).strip()
        lines = "\n".join("> " + line for line in inner.splitlines())
        return "\n\n" + lines + "\n\n"
    if tag == "p":
        text = inline(node, stats).strip()
        return f"\n\n{text}\n\n" if text else ""
    if tag in ("div", "section", "article", "span"):
        return "".join(render_block(c, stats, level + 1) if isinstance(c, Tag)
                       else inline(c, stats) for c in node.children)

    return inline(node, stats)


def clean(body_html: str) -> tuple[str, dict]:
    stats = Stats()
    soup = BeautifulSoup(body_html, "html.parser")
    for t in soup.find_all(DROP_TAGS):
        t.decompose()

    parts = []
    for child in soup.contents:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                parts.append(_escape_text(text) + "\n\n")
        elif isinstance(child, Tag):
            parts.append(render_block(child, stats))

    md = "".join(parts)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = md.strip() + "\n"
    return md, stats.as_dict()


def main() -> None:
    import sys
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("outputs/aliyun_src/23794316.html")
    raw = src.read_text(encoding="utf-8")
    if "<body" in raw:
        raw = raw.split("<body>", 1)[1].split("</body>", 1)[0]
    md, stats = clean(raw)
    print(md)
    print("STATS=", stats)


if __name__ == "__main__":
    main()
