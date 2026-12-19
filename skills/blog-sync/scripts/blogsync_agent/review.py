"""发布前审校：标题/正文/图片/代码块/表格/错别字启发式检查，并生成概述与评价。"""
from __future__ import annotations

import html
import re

TYPO_PATTERNS = ["的的", "了了", "在在", "是是", "和和", "有有", "不不", "我我"]
PLACEHOLDERS = ("TODO", "待补充", "待完善", "XXX", "xxx", "FIXME")


def _plain(body_html: str) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", body_html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html.unescape(text).split())


def _without_code(body_html: str) -> str:
    return re.sub(r"<pre\b.*?</pre>", " ", body_html, flags=re.S | re.I)


def check(article: dict, enhanced: dict) -> dict:
    body = article.get("body_html", "") or ""
    title = str(enhanced.get("title") or article.get("title") or "").strip()
    blockers: list[str] = []
    warnings: list[str] = []

    if not title:
        blockers.append("标题为空")
    plain = _plain(body)
    if len(plain) < 100:
        blockers.append(f"正文过短（{len(plain)} 字）")

    imgs = re.findall(r"<img\b[^>]*>", body, re.I)
    lazy_without_src = [
        tag for tag in imgs if "data-src" in tag.lower() and "src=" not in tag.lower()
    ]
    if lazy_without_src:
        warnings.append(f"{len(lazy_without_src)} 张懒加载图片缺少 src，需平台清理器转换")
    if not imgs:
        warnings.append("正文没有图片，若原文有图请检查抓取结果")

    pre_count = len(re.findall(r"<pre\b", body, re.I))
    table_count = len(re.findall(r"<table\b", body, re.I))
    outside_code = _without_code(body)
    if "```" in outside_code:
        warnings.append("正文存在未闭合的 Markdown 代码围栏")
    if re.search(r"(^|\s)##\s", outside_code):
        warnings.append("正文存在字面 Markdown 标题标记")
    if "**" in outside_code:
        warnings.append("正文存在字面 Markdown 加粗标记")

    for pattern in TYPO_PATTERNS:
        if pattern in plain:
            warnings.append(f"可能出现重复字词：{pattern}")
    for word in PLACEHOLDERS:
        if word in plain:
            warnings.append(f"正文仍有占位符：{word}")

    stats = {
        "chars": len(plain),
        "images": len(imgs),
        "code_blocks": pre_count,
        "tables": table_count,
    }
    return {
        "passed": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "stats": stats,
    }


def build_comment(article: dict, enhanced: dict, review: dict) -> str:
    title = str(enhanced.get("title") or article.get("title") or "").strip()
    abstract = str(enhanced.get("abstract") or "").strip()
    stats = review.get("stats") or {}
    lead = abstract[:90].rstrip("，。；、") if abstract else "内容围绕实战展开"
    return (
        f"这篇《{title}》{lead}。全文约 {stats.get('chars', 0)} 字，"
        f"配有 {stats.get('images', 0)} 张图片、{stats.get('code_blocks', 0)} 个代码块"
        f"和 {stats.get('tables', 0)} 个表格，便于按步骤复现。欢迎交流实践中遇到的问题。"
    )
