"""可选 LLM 文本增强层（ OpenAI 兼容 /chat/completions ）。

职责严格限定在文本：标题语义截断、摘要生成、结构风险提示。
不改写 body_html —— 平台专用清理器已经处理结构，模型改写会破坏代码块卡片。
无 Key / 未启用 / 调用失败时自动降级到规则版，保证同步链路不受影响。
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.request


def plain_text(fragment: str, limit: int = 5000) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", fragment, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def rule_title(title: str, max_len: int = 100) -> str:
    title = " ".join(title.split())
    if len(title) <= max_len:
        return title
    cut = title[:max_len]
    for sep in ("）", "]", ")", "：", ":", "，", "、", " ", "（", "["):
        idx = cut.rfind(sep)
        if idx >= max_len * 0.6:
            return cut[:idx].rstrip(" ，、：:") + "…"
    return cut.rstrip() + "…"


def rule_abstract(body_html: str, limit: int = 200) -> str:
    text = plain_text(body_html)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body = "".join(lines) if lines else text
    body = re.sub(r"[*_`]", "", body)
    if len(body) <= limit:
        return body
    cut = body[:limit]
    for sep in ("。", "；", "，", " "):
        idx = cut.rfind(sep)
        if idx > limit * 0.5:
            return cut[: idx + 1]
    return cut


def _extract_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = content.split("```", 2)[1]
        if content.lstrip().startswith("json"):
            content = content.lstrip()[4:]
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON 对象")
    data = json.loads(content[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回的不是 JSON 对象")
    return data


def _chat(base_url: str, model: str, api_key: str, prompt: str, timeout: int) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": 1200,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


PROMPT = """你是博客同步助手。只输出一个 JSON 对象，不要输出其它文字。
根据文章标题和正文摘要，生成：
- title: 简洁准确的中文标题，不超过 {title_max} 字，保留关键技术词，不要加书名号或后缀。
- abstract: 一段中文摘要，不超过 {abstract_max} 字，概括核心内容，不要使用 Markdown 标记。
- notes: 如果你发现正文存在明显结构风险（懒加载图片、可疑嵌套、超长代码块等），用一句话说明；否则为空字符串。

原标题：{title}
正文摘录：{excerpt}

输出格式：{{"title":"...","abstract":"...","notes":"..."}}"""


def enhance(article: dict, harness_cfg: dict, enabled: bool = True) -> dict:
    """就地更新 article['enhanced']，返回增强结果。失败时保留规则版。"""
    cfg = dict(harness_cfg.get("llm") or {})
    title_max = int(cfg.get("title_max_len", 100))
    abstract_max = int(cfg.get("abstract_max_len", 200))
    raw_title = article.get("title", "")
    result = {
        "title": rule_title(raw_title, title_max),
        "abstract": rule_abstract(article.get("body_html", ""), abstract_max),
        "notes": "",
        "provider": "rule",
    }
    article["enhanced"] = result

    if not enabled or not cfg.get("enabled"):
        return result
    api_key = os.environ.get(str(cfg.get("api_key_env", "OPENAI_API_KEY")), "").strip()
    if not api_key:
        result["notes"] = f"未设置环境变量 {cfg.get('api_key_env')}，使用规则版"
        return result

    excerpt = plain_text(article.get("body_html", ""), limit=4000)
    prompt = PROMPT.format(
        title_max=title_max,
        abstract_max=abstract_max,
        title=raw_title,
        excerpt=excerpt,
    )
    try:
        content = _chat(
            str(cfg.get("base_url", "https://api.openai.com/v1")),
            str(cfg.get("model", "gpt-4o-mini")),
            api_key,
            prompt,
            int(cfg.get("timeout", 30)),
        )
        data = _extract_json(content)
        title = " ".join(str(data.get("title") or "").split())
        abstract = " ".join(str(data.get("abstract") or "").split())
        if title:
            result["title"] = rule_title(title, title_max)
        if abstract:
            result["abstract"] = abstract[:abstract_max]
        result["notes"] = str(data.get("notes") or "")[:300]
        result["provider"] = str(cfg.get("model", "llm"))
    except (urllib.error.URLError, KeyError, ValueError, json.JSONDecodeError, TimeoutError) as exc:
        result["notes"] = f"LLM 调用失败，已降级规则版: {type(exc).__name__}: {exc}"[:300]

    article["enhanced"] = result
    return result
