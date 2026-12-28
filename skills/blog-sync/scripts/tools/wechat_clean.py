"""博客园正文 HTML → 微信公众号内联 CSS HTML。

微信公众号编辑器会过滤 <style>/class/id/data-* 属性，只保留部分 inline style；
GIF 动图按项目约定转为提示文字；代码块逐行转 <p> 保证换行不丢；表格补齐边框样式。

用法:
    python tools/wechat_clean.py <article.json|*.html> [--out PATH]

也可作为模块:
    from wechat_clean import clean, fit_title, img_urls, html_to_text
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

TITLE_LIMIT = 64  # 微信公众号标题上限（字符）

# 微信编辑器对正文块默认「两端对齐(justify)」，中英混排时字间距被拉大。
# 项目约定：所有正文内容统一左对齐（图片仍保持居中排版），故每个块级样式都带 text-align: left。
WRAPPER = (
    "max-width: 100%; margin: 0 auto; padding: 0; text-align: left; "
    "font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
    "'Helvetica Neue', Arial, sans-serif; font-size: 16px; color: #333; line-height: 1.8;"
)
P = "font-size: 16px; line-height: 1.8; color: #333; margin: 12px 0; letter-spacing: .5px; text-align: left;"
H1 = "font-size: 22px; font-weight: bold; color: #1a1a1a; margin: 26px 0 14px; line-height: 1.4; text-align: left;"
H2 = ("font-size: 20px; font-weight: bold; color: #1a1a1a; margin: 24px 0 12px; "
      "line-height: 1.4; border-left: 4px solid #576b95; padding-left: 10px; text-align: left;")
H3 = "font-size: 18px; font-weight: bold; color: #1a1a1a; margin: 20px 0 10px; line-height: 1.4; text-align: left;"
H4 = "font-size: 16px; font-weight: bold; color: #1a1a1a; margin: 16px 0 8px; line-height: 1.4; text-align: left;"
UL = "margin: 12px 0; padding-left: 24px; font-size: 16px; line-height: 1.8; color: #333; text-align: left;"
LI = "margin: 6px 0; font-size: 16px; line-height: 1.8; color: #333; text-align: left;"
QUOTE = ("border-left: 4px solid #d0d0d0; padding: 10px 16px; margin: 16px 0; "
         "background-color: #f7f7f7; color: #666; font-size: 15px; line-height: 1.7; text-align: left;")
INLINE_CODE = ("background-color: #f0f0f0; color: #c7254e; padding: 2px 6px; "
               "border-radius: 3px; font-family: Consolas, 'Courier New', monospace; font-size: 90%;")
# 微信公众号会过滤接近白色的浅色文字（防白字隐藏内容），深色代码块里的浅色字会被重置成深色，
# 导致「深底深字」不可读。因此统一用 GitHub 风格浅色底 + 深色字，对比度天然安全。
PRE_BOX = ("background-color: #f6f8fa; border: 1px solid #e1e4e8; border-radius: 6px; "
           "padding: 14px 16px; margin: 16px 0; overflow-x: auto; "
           "font-family: Consolas, 'Courier New', monospace; font-size: 14px; color: #24292e; "
           "text-align: left; white-space: normal; word-break: normal;")
PRE_LINE = ("font-family: Consolas, 'Courier New', monospace; font-size: 14px; "
            "line-height: 1.6; color: #24292e; margin: 0; white-space: pre-wrap; "
            "word-break: break-all; text-align: left;")
# 代码块「样式收敛锚点」：代码块结束后紧跟一个把字体/底色/换行规则全部重置回正文的普通段落。
# 微信 ProseMirror 在分段粘贴时若光标停在代码框内，后续正文会被继续塞进代码框（灰底 + 窄列竖排），
# 这个锚点保证代码框后面永远有一个明确收敛的正文块。
RESET_P = (P + " font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
           "'Helvetica Neue', Arial, sans-serif; white-space: normal; word-break: normal; "
           "background-color: transparent; border: 0; border-radius: 0; overflow: visible;")
CODE_BOX_FLAG = "data-wx-code-box"
CODE_LINE_FLAG = "data-wx-code-line"
CODE_BOX_MARK = "#f6f8fa"  # wechat_sync 用 style 特征识别代码块容器
TABLE = "width: 100%; border-collapse: collapse; margin: 16px 0; font-size: 14px;"
CELL = "border: 1px solid #ddd; padding: 8px 10px; text-align: left; line-height: 1.6;"
IMG = "max-width: 100%; height: auto; display: block; margin: 16px auto; border-radius: 4px;"
A = "color: #576b95; text-decoration: none;"
HR = "border: none; border-top: 1px solid #e5e5e5; margin: 24px 0;"
HINT = ("background-color: #fff8e6; border-left: 4px solid #f0ad4e; padding: 10px 14px; "
        "margin: 16px 0; color: #8a6d3b; font-size: 14px; line-height: 1.7; "
        "word-break: break-all; text-align: left;")

HEADING_STYLES = {"h1": H1, "h2": H2, "h3": H3, "h4": H4, "h5": H4, "h6": H4}
KEEP_ATTRS = {"src", "href", "alt", "style", "colspan", "rowspan"}


def fit_title(title: str, limit: int = TITLE_LIMIT) -> str:
    """微信标题 64 字上限：超长时按语义边界回退，避免半个括号/半个词。

    特别注意「只超出几个字」的情况：早期版本一律回退到最后一个空格，
    会把 65 字标题砍成 59 字并丢掉尾部关键词（如「端口耗尽？」）。
    超出 <= 6 字时只裁掉尾部标点/空格，保留完整语义。
    """
    title = (title or "").strip()
    if len(title) <= limit:
        return title
    cut = title[:limit]
    if len(title) - limit <= 6:
        return cut.rstrip(" ,，:：;；、(（?？!！").strip() or cut
    for open_ch, close_ch in (("(", ")"), ("（", "）"), ("【", "】"),
                              ("《", "》"), ("[", "]"), ("「", "」")):
        idx = cut.rfind(open_ch)
        if idx != -1 and cut.find(close_ch, idx) == -1:
            return cut[:idx].rstrip(" ,，:：;；、(（").strip() or cut
    marks = list(re.finditer(r"[\s,，。:：;；、)）】》?？!！]", cut))
    if marks and 0 < len(cut) - marks[-1].end() < 24:
        cut = cut[:marks[-1].end()]
    return cut.rstrip(" ,，:：;；、(（").strip() or cut


def strip_attrs(tag) -> None:
    """微信编辑器会过滤 class/id/data-*/on* 等属性，先自行清理避免脏 HTML。"""
    for key in list(tag.attrs):
        if key.lower() not in KEEP_ATTRS:
            del tag.attrs[key]


def clean(body_html: str, base_url: str = "") -> str:
    """把博客园清洗后的 HTML 转成微信公众号可粘贴的内联 CSS HTML。"""
    soup = BeautifulSoup(body_html, "html.parser")

    # 1) 图片：data-src 回退、绝对化、GIF 按项目约定转提示文字
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        if not src or src.startswith("data:"):
            img.decompose()
            continue
        if base_url:
            src = urljoin(base_url, src)
        if re.search(r"\.gif(\?|#|$)", src, re.I):
            alt = (img.get("alt") or "动图").strip()
            hint = soup.new_tag("p")
            hint["style"] = HINT
            hint.string = f"【动图】{alt}（微信公众号不支持 GIF 动图，请前往原文查看：{src}）"
            img.replace_with(hint)
            continue
        img["src"] = src
        img["style"] = IMG
        strip_attrs(img)

    # 2) <pre> 代码块：逐行转 <p>，缩进用不换行空格保留
    #    代码行打 CODE_LINE_FLAG，避免步骤 4 把等宽 PRE_LINE 覆盖成正文 P 样式。
    for pre in soup.find_all("pre"):
        text = pre.get_text("", strip=False).rstrip("\n")
        box = soup.new_tag("section")
        box["style"] = PRE_BOX
        box[CODE_BOX_FLAG] = "1"
        for line in text.split("\n"):
            p = soup.new_tag("p")
            p["style"] = PRE_LINE
            p[CODE_LINE_FLAG] = "1"
            m = re.match(r"^( *)", line)
            n = len(m.group(1)) if m else 0
            content = "\u00a0" * n + line[n:]
            p.string = content if content else "\u00a0"
            box.append(p)
        pre.replace_with(box)

    # 3) 行内代码
    for code in soup.find_all("code"):
        code["style"] = INLINE_CODE
        strip_attrs(code)

    # 4) 标题 / 段落 / 列表 / 引用 / 链接 / 分隔线
    for tag in soup.find_all(list(HEADING_STYLES) + ["p", "ul", "ol", "li", "blockquote", "a", "hr", "strong", "b", "em", "i", "del"]):
        if tag.get(CODE_LINE_FLAG) == "1":
            continue  # 代码行保留 PRE_LINE 等宽样式，不能被正文 P 覆盖
        name = tag.name.lower()
        style = HEADING_STYLES.get(name) or {
            "p": P, "ul": UL, "ol": UL, "li": LI,
            "blockquote": QUOTE, "a": A, "hr": HR,
        }.get(name)
        if style:
            tag["style"] = style
        strip_attrs(tag)

    # 5) 表格：微信粘贴 <table> 容易丢边框，全部内联化
    for table in soup.find_all("table"):
        table["style"] = TABLE
        strip_attrs(table)
        for cell in table.find_all(["th", "td"]):
            cell["style"] = CELL
            strip_attrs(cell)
        for row in table.find_all("tr"):
            strip_attrs(row)

    # 6) 包裹容器 + 兜底清理残留属性
    wrapper = soup.new_tag("section")
    wrapper["style"] = WRAPPER
    for node in list(soup.contents):
        wrapper.append(node.extract())
    for tag in wrapper.find_all(True):
        strip_attrs(tag)
        # 正文统一左对齐：覆盖博客园原文自带的 text-align:center/right/justify。
        # 图片（IMG）除外——它靠 display:block + margin:auto 居中，保持原有居中排版。
        if tag.name != "img":
            st = tag.get("style", "")
            if st and re.search(r"text-align\s*:", st, re.I):
                tag["style"] = re.sub(r"text-align\s*:\s*[^;]+", "text-align: left", st, flags=re.I)

    # 7) 代码块样式收敛（2026-12-24 修复，严重格式 bug）
    #    微信 ProseMirror 分段粘贴时，若光标停在代码框内，后续正文（h2/table/图片）会被继续
    #    插进代码框，继承灰底、overflow-x 与窄列竖排。此处给每个顶层代码块容器之后插入一个
    #    把字体/底色/换行规则全部重置回正文的普通段落，让代码样式在完结处明确收敛。
    for node in list(wrapper.children):
        if not getattr(node, "name", None):
            continue
        st = node.get("style", "") or ""
        is_box = CODE_BOX_MARK in st or any(
            CODE_BOX_MARK in (c.get("style", "") or "") for c in node.find_all(True)
        )
        if not is_box:
            continue
        nxt = node.find_next_sibling()
        if (getattr(nxt, "name", None) == "p"
                and "background-color: transparent" in (nxt.get("style", "") or "")):
            continue  # 已有收敛锚点，不重复插入
        anchor = soup.new_tag("p")
        anchor["style"] = RESET_P
        anchor.string = "\u00a0"
        node.insert_after(anchor)
    for tag in wrapper.find_all(True):
        for flag in (CODE_BOX_FLAG, CODE_LINE_FLAG):
            tag.attrs.pop(flag, None)
    return str(wrapper)


def img_urls(body_html: str) -> list[str]:
    soup = BeautifulSoup(body_html, "html.parser")
    out: list[str] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        if src.startswith("http") and src not in out:
            out.append(src)
    return out


def html_to_text(body_html: str) -> str:
    return BeautifulSoup(body_html, "html.parser").get_text(" ", strip=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="article.json（含 html 字段）或 .html 文件")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    src = Path(args.source)
    raw = src.read_text(encoding="utf-8")
    if src.suffix.lower() == ".json":
        data = json.loads(raw)
        body_html = data.get("html") or data.get("body_html") or ""
        title = data.get("title", "")
        base = data.get("source", "")
    else:
        body_html = raw
        title = ""
        base = ""
    result = clean(body_html, base)
    out = Path(args.out) if args.out else src.parent / "article_wechat.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(result, encoding="utf-8")
    print(f"标题: {title}")
    print(f"实用标题: {fit_title(title)} ({len(fit_title(title))} 字)")
    print(f"正文字数: {len(html_to_text(result))}")
    print(f"图片数: {len(img_urls(result))}")
    print(f"表格数: {result.count('<table')}")
    print(f"代码块行数: {result.count('Courier New')}")
    print(f"OUT: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
