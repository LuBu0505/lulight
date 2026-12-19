"""抓取博客园文章并转换为知乎编辑器友好的 HTML。

用法:
    python tools/fetch_cnblogs.py <文章URL> [--out zhihu_out]

输出:
    <out>/<文章ID>.json   含 title / source / html
    <out>/<文章ID>.html   便于人工核对的完整 HTML 存档
并在标准输出打印一行 RESULT_JSON={...} 供调用方解析。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 允许保留的标签（其余标签只保留内部文字）
ALLOWED = {
    "p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote",
    "strong", "b", "em", "i", "code", "pre", "a", "hr", "img",
    "table", "thead", "tbody", "tr", "th", "td", "sup", "sub", "del", "br",
}
VOID = {"br", "hr", "img"}
BLOCK = {"p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "pre", "table", "tr", "td", "th"}
# 博客园常用 h1 当章节标题，知乎正文里 h1 过大，压成 h2
HEADING_MAP = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4"}
DROP_WITH_CONTENT = {"script", "style", "iframe", "svg", "noscript", "form"}


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def extract_title(page: str) -> str:
    for pattern in (
        r'<a[^>]*id="cb_post_title_url"[^>]*>(.*?)</a>',
        r'<h1[^>]*class="postTitle"[^>]*>(.*?)</h1>',
        r"<title>(.*?)</title>",
    ):
        m = re.search(pattern, page, re.S | re.I)
        if m:
            text = plain_text(m.group(1))
            text = re.sub(r"\s*-\s*博客园\s*$", "", text).strip()
            if text:
                return text
    raise RuntimeError("未能从页面提取标题")


def extract_body(page: str) -> str:
    start = re.search(r'<div[^>]*id="cnblogs_post_body"[^>]*>', page, re.I)
    if not start:
        raise RuntimeError("未找到 #cnblogs_post_body，页面结构可能已变化")
    i = start.end()
    depth = 1
    for m in re.finditer(r"<(/?)div\b[^>]*>", page[i:], re.I):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return page[i: i + m.start()]
    raise RuntimeError("正文 div 未闭合")


def plain_text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


class ZhihuHTMLCleaner(HTMLParser):
    """把任意博客 HTML 收敛成知乎编辑器可接受的干净片段。"""

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url.rstrip("/")
        self.out: list[str] = []
        self.stack: list[str] = []          # 当前打开的允许标签
        self.skip_stack: list[str] = []     # 需要整段丢弃的标签
        self.pending_text: list[str] = []   # 待包 <p> 的裸文本

    # ---- 文本 ----
    def handle_data(self, data: str) -> None:
        if self.skip_stack:
            return
        # 只要处在任一标签内部就直接输出，避免把 <a> 的文字挤到链接外面
        if self.stack:
            self.out.append(html.escape(data, quote=False))
        else:
            self.pending_text.append(data)

    def flush_text(self) -> None:
        text = "".join(self.pending_text)
        self.pending_text.clear()
        text = text.strip()
        if text and text != "\xa0":
            self.out.append(f"<p>{html.escape(text, quote=False)}</p>")

    # ---- 标签 ----
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            self.skip_stack.append(tag)
            return
        if self.skip_stack:
            return
        if tag in HEADING_MAP or tag in ALLOWED:
            self.flush_text()
            name = HEADING_MAP.get(tag, tag)
            self.out.append(self._open_tag(name, attrs))
            if name not in VOID:
                self.stack.append(name)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.skip_stack:
            if tag == self.skip_stack[-1]:
                self.skip_stack.pop()
            return
        if tag in HEADING_MAP or tag in ALLOWED:
            name = HEADING_MAP.get(tag, tag)
            if name in VOID:
                return
            if name in self.stack:
                while self.stack:
                    top = self.stack.pop()
                    self.out.append(f"</{top}>")
                    if top == name:
                        break
            if not self.stack:
                self.flush_text()

    def close(self) -> None:
        super().close()
        self.flush_text()
        while self.stack:
            top = self.stack.pop()
            self.out.append(f"</{top}>")

    # ---- 属性过滤 ----
    def _open_tag(self, name: str, attrs: list[tuple[str, str | None]]) -> str:
        if name in VOID:
            if name == "br":
                return "<br>"
            if name == "hr":
                return "<hr>"
            if name == "img":
                # 博客园图片多为 lazyload：<img data-src="..." class="lazyload">，
                # 只读 src 会把全部图片丢掉；按 src / data-src / data-original 依次回退。
                src = (self._attr(attrs, "src") or self._attr(attrs, "data-src")
                       or self._attr(attrs, "data-original"))
                if not src:
                    return ""
                src = self._absolute(src)
                if src.startswith("data:"):
                    return ""
                alt = self._attr(attrs, "alt") or ""
                return f'<img src="{html.escape(src, quote=True)}" alt="{html.escape(alt, quote=True)}">'
        if name == "a":
            href = self._attr(attrs, "href")
            if not href or href.startswith(("javascript:", "#")):
                return "<span>"  # 无有效链接时退化为纯文本容器
            href = self._absolute(href)
            return f'<a href="{html.escape(href, quote=True)}">'
        return f"<{name}>"

    @staticmethod
    def _attr(attrs, key: str) -> str | None:
        for k, v in attrs:
            if k.lower() == key:
                return v
        return None

    def _absolute(self, url: str) -> str:
        url = url.strip()
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("/"):
            return self.base_url + url
        return url


def sanitize(body: str, base_url: str) -> str:
    cleaner = ZhihuHTMLCleaner(base_url)
    cleaner.feed(re.sub(r"<!--.*?-->", "", body, flags=re.S))
    cleaner.close()
    text = "".join(cleaner.out)
    text = text.replace("<span>", "").replace("</span>", "")
    text = re.sub(r"<p>\s*(?:&nbsp;|\s)*</p>", "", text)
    text = re.sub(r"<p>(?:\s|&nbsp;)*", "<p>", text)
    text = re.sub(r"(?:&nbsp;|\s)+(?=</p>)", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def article_id(url: str) -> str:
    m = re.search(r"/p/(\d+)", url)
    if m:
        return m.group(1)
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"[^\w.-]", "_", tail) or "article"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--out", default=str(ROOT / "zhihu_out"))
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    page = fetch(args.url)
    title = extract_title(page)
    body_html = sanitize(extract_body(page), args.url)

    aids = article_id(args.url)
    data = {"title": title, "source": args.url, "html": body_html}
    json_path = out_dir / f"{aids}.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    document = (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(title)}</title>\n</head>\n<body>\n{body_html}\n"
        f'<hr>\n<p>原文：<a href="{args.url}">{args.url}</a></p>\n</body>\n</html>\n'
    )
    html_path = out_dir / f"{aids}.html"
    html_path.write_text(document, encoding="utf-8")

    images = len(re.findall(r"<img\b", body_html))
    chars = len(re.sub(r"<[^>]+>", "", body_html))
    print(f"标题: {title}")
    print(f"正文字数: {chars}")
    print(f"图片数量: {images}")
    print(f"JSON: {json_path}")
    print(f"HTML: {html_path}")
    print("RESULT_JSON=" + json.dumps(
        {"title": title, "id": aids, "json": str(json_path), "html": str(html_path),
         "images": images, "chars": chars},
        ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
