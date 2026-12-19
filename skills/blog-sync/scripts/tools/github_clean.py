"""博客园 HTML → GitHub Flavored Markdown (GFM) 格式引擎。

GitHub Wiki 正文是 Markdown（GFM），因此把博客园富文本 HTML 无损转成 Markdown：
标题层级、代码块（含语言标注）、表格、列表、引用、内联代码、链接、图片、分割线。

用法:
    from github_clean import clean
    markdown, stats = clean(html_fragment, base_url="https://www.cnblogs.com/...")
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

# Wiki 页面标题由「Page name」单独提供，正文从 ## 起；h1/h2 都压成 ##
HEADING_MAP = {f"h{i}": (2 if i <= 2 else i) for i in range(1, 7)}
DROP_TAGS = {"script", "style", "iframe", "svg", "noscript", "form", "button", "select"}
BLOCK_TAGS = {"p", "div", "section", "article", "blockquote", "ul", "ol", "li",
              "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table", "hr"}

# <br> 用占位符过完整段空白压缩，最后统一还原成 GFM 硬换行（两个空格 + \n）
BR_TOKEN = "\x00GHBR\x00"


class Stats:
    def __init__(self) -> None:
        self.headings = 0
        self.code_blocks = 0
        self.code_chars = 0
        self.inline_code = 0
        self.tables = 0
        self.table_rows = 0
        self.links = 0
        self.images = 0
        self.hr = 0
        self.blockquotes = 0
        self.list_items = 0

    def as_dict(self) -> dict:
        return vars(self)


def _escape_text(text: str) -> str:
    """转义 Markdown 中会误触发格式的字符（保留中文标点）。"""
    text = text.replace("\\", "\\\\")
    return re.sub(r"([*_`\[\]])", r"\\\1", text)


def _abs(url: str, base: str) -> str:
    url = (url or "").strip()
    if not url or url.startswith(("data:", "javascript:", "mailto:")):
        return url
    if url.startswith("//"):
        return "https:" + url
    if base and not re.match(r"^[a-zA-Z][\w+.-]*://", url) and not url.startswith("#"):
        return urljoin(base, url)
    return url


def guess_lang(code: str) -> str:
    """代码块无 class 标注时，用保守规则推断语言（不确定就留空交给 GitHub）。"""
    c = code.strip()
    if (re.search(r"^\s*(import\s+java\.|package\s+[\w.]+;)", c, re.M)
            or re.search(r"\bcatch\s*\(\s*\w+\s+\w+\s*\)", c)
            or "System.out." in c or "public static void main" in c):
        return "java"
    if re.search(r"^\s*(def |class )", c, re.M) and ("print(" in c or "self." in c):
        return "python"
    if re.search(r"^\s*(const |let |var |function |=>|console\.)", c, re.M):
        return "javascript"
    if re.search(r"(Get-|Write-Host|Set-|New-|\$\w+\s*=)", c) and "{" in c:
        return "powershell"
    if re.search(r"^\s*(SELECT|INSERT|UPDATE|CREATE TABLE|ALTER TABLE)\s", c, re.I | re.M):
        return "sql"
    if c.startswith(("{", "[")) and c.endswith(("}", "]")) and '"' in c:
        return "json"
    if re.search(r"^\s*(az |kubectl |docker |git |npm |#!/bin/(ba)?sh)", c, re.M):
        return "bash"
    if "using System" in c or "Console.WriteLine" in c:
        return "csharp"
    return ""


def _code_span(text: str, stats: Stats) -> str:
    stats.inline_code += 1
    text = text.replace("\n", " ")
    if "`" not in text:
        return f"`{text}`"
    if "``" not in text:
        return f"`` {text} ``"
    return f"``` {text} ```"


def inline(node: Tag | NavigableString, stats: Stats, base: str) -> str:
    """渲染行内节点为 GFM。"""
    if isinstance(node, NavigableString):
        return _escape_text(str(node))

    tag = node.name.lower() if node.name else ""
    if tag in DROP_TAGS:
        return ""

    children = "".join(inline(c, stats, base) for c in node.children)

    if tag in ("strong", "b"):
        return f"**{children.strip()}**" if children.strip() else children
    if tag in ("em", "i"):
        return f"*{children.strip()}*" if children.strip() else children
    if tag in ("del", "s", "strike"):
        return f"~~{children.strip()}~~" if children.strip() else children
    if tag == "code":
        return _code_span(node.get_text(), stats)
    if tag == "a":
        href = _abs(node.get("href", ""), base)
        stats.links += 1
        if not href or href.startswith(("javascript:", "#")):
            return children
        label = (children or "").strip()
        # 链接文字本身就是地址时输出裸 URL，避免 [url](url) 重复
        if not label or label == href or label.rstrip("/") == href.rstrip("/"):
            return href
        return f"[{label}]({href})"
    if tag == "img":
        src = (node.get("data-src") or node.get("data-original")
               or node.get("src") or "").strip()
        if not src or src.startswith("data:"):
            return ""
        src = _abs(src, base)
        stats.images += 1
        alt = (node.get("alt", "") or "").replace("]", "\\]").replace("[", "\\[")
        return f"![{alt}]({src})"
    if tag == "br":
        return BR_TOKEN
    if tag in BLOCK_TAGS:
        return re.sub(r"\s+", " ", children).strip()
    return children


def render_pre(node: Tag, stats: Stats) -> str:
    code_node = node.find("code") or node
    code = html.unescape(code_node.get_text())
    code = code.replace("\xa0", " ").rstrip("\n")

    lang = ""
    for src in (node, code_node):
        for cls in (src.get("class") or []):
            m = re.search(r"(?:language-|brush:|lang-|highlight-)([\w+#.-]+)", str(cls), re.I)
            if m:
                lang = m.group(1).rstrip(";.").lower()
                break
        if not lang:
            for key in ("data-lang", "data-language"):
                if src.get(key):
                    lang = str(src.get(key)).strip().lower()
                    break
        if lang:
            break

    lang = {
        "csharp": "csharp", "c#": "csharp", "js": "javascript", "py": "python",
        "ts": "typescript", "sh": "bash", "shell": "bash", "ps": "powershell",
        "plain": "", "text": "", "none": "", "html": "html",
    }.get(lang, lang)
    if not lang:
        lang = guess_lang(code)

    stats.code_blocks += 1
    stats.code_chars += len(code)
    fence = "```"
    while fence in code:
        fence += "`"
    return "\n\n" + fence + lang + "\n" + code + "\n" + fence + "\n\n"


def render_table(node: Tag, stats: Stats, base: str) -> str:
    rows: list[list[str]] = []
    for tr in node.select("tr"):
        cells = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = inline(cell, stats, base).replace("|", "\\|")
            text = re.sub(r"\s+", " ", text).strip()
            cells.append(text)
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    stats.tables += 1
    stats.table_rows += len(rows)
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |",
           "| " + " | ".join(["---"] * width) + " |"]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n\n" + "\n".join(out) + "\n\n"


def render_block(node: Tag, stats: Stats, base: str, level: int = 0) -> str:
    tag = node.name.lower() if node.name else ""

    if tag in DROP_TAGS:
        return ""
    if tag == "pre":
        return render_pre(node, stats)
    if tag == "table":
        return render_table(node, stats, base)
    if tag == "hr":
        stats.hr += 1
        return "\n\n---\n\n"
    if tag in HEADING_MAP:
        stats.headings += 1
        text = re.sub(r"\s+", " ", inline(node, stats, base)).strip()
        text = re.sub(r"^\*\*|\*\*$", "", text)
        return "\n\n" + "#" * HEADING_MAP[tag] + " " + text + "\n\n"
    if tag in ("ul", "ol"):
        ordered = tag == "ol"
        items = []
        for i, li in enumerate(node.find_all(["li"], recursive=False), 1):
            parts = [render_block(c, stats, base, level + 1)
                     if isinstance(c, Tag) and c.name in BLOCK_TAGS
                     else inline(c, stats, base) for c in li.children]
            text = "".join(parts)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            prefix = f"{i}. " if ordered else "- "
            stats.list_items += 1
            items.append(prefix + text.replace("\n", "\n  "))
        return "\n\n" + "\n".join(items) + "\n\n"
    if tag == "blockquote":
        stats.blockquotes += 1
        inner = "".join(render_block(c, stats, base, level + 1)
                        if isinstance(c, Tag) else inline(c, stats, base)
                        for c in node.children)
        inner = re.sub(r"\n{3,}", "\n\n", inner).strip()
        lines = "\n".join("> " + line for line in inner.splitlines())
        return "\n\n" + lines + "\n\n"
    if tag == "p":
        # 不能直接 inline(node)：p 属于 BLOCK_TAGS，会把 <br> 压成空格
        text = "".join(inline(c, stats, base) for c in node.children).strip()
        return f"\n\n{text}\n\n" if text else ""
    if tag in ("div", "section", "article", "span"):
        return "".join(render_block(c, stats, base, level + 1)
                       if isinstance(c, Tag) else inline(c, stats, base)
                       for c in node.children)

    return inline(node, stats, base)


def clean(body_html: str, base_url: str = "") -> tuple[str, dict]:
    """把博客园正文 HTML 转成 GFM Markdown，返回 (markdown, 统计字典)。"""
    stats = Stats()
    soup = BeautifulSoup(body_html, "html.parser")

    for t in soup.find_all(list(DROP_TAGS)):
        t.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()

    # 博客园 syntaxhighlighter 容器：把 <div class="cnblogs_code"><pre> 提出来，
    # 避免工具栏文本混进正文，同时保留 <pre> 的 class（语言标注）。
    for div in soup.select("div[class*='cnblogs_code']"):
        pre = div.find("pre")
        if pre:
            div.replace_with(pre)

    # lazyload 图片统一提升为 src，方便 inline() 读取
    for img in soup.find_all("img"):
        src = (img.get("data-src") or img.get("data-original")
               or img.get("src") or "").strip()
        if src:
            img["src"] = _abs(src, base_url)

    parts = []
    for child in soup.contents:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                parts.append(_escape_text(text) + "\n\n")
        elif isinstance(child, Tag):
            parts.append(render_block(child, stats, base_url))

    md = "".join(parts)
    md = md.replace("\xa0", " ")
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = md.strip() + "\n"
    # 最后还原 <br>：GFM 硬换行 = 行尾两个空格 + 换行
    md = md.replace(BR_TOKEN, "  \n")
    return md, stats.as_dict()


def main() -> None:
    import sys
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("outputs/github/23909790.html")
    raw = src.read_text(encoding="utf-8")
    if "<body" in raw:
        raw = raw.split("<body>", 1)[1].split("</body>", 1)[0]
    md, stats = clean(raw, "https://www.cnblogs.com/lulight/p/23909790")
    print(md)
    print("STATS=", stats)


if __name__ == "__main__":
    main()
