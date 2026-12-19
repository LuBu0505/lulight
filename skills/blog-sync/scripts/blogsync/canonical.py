"""统一文章契约：一次抓取，产出所有平台共用的 canonical article.json。

从 tools/fetch_cnblogs.py 复用公开抓取逻辑；body_html 为 #cnblogs_post_body
的内部 HTML，四个发布脚本的清理器都接受这个形状。发布脚本通过环境变量
BLOGSYNC_ARTICLE_JSON 复用这里的 body_html，避免每个平台重复抓取。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from .config import ROOT
from .fsutil import ensure_dir, native_write

sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

import fetch_cnblogs  # noqa: E402


def _stats(body_html: str) -> dict:
    plain = re.sub(r"<[^>]+>", " ", body_html)
    plain = re.sub(r"\s+", " ", plain).strip()
    return {
        "chars": len(plain),
        "images": len(re.findall(r"<img\b", body_html, re.I)),
        "code_blocks": len(re.findall(r"<pre\b", body_html, re.I)),
        "tables": len(re.findall(r"<table\b", body_html, re.I)),
    }


def build_article(url: str, article_dir: Path) -> dict:
    """抓取并落盘 canonical 文章。"""
    page_html = fetch_cnblogs.fetch(url)
    title = fetch_cnblogs.extract_title(page_html)
    body_html = fetch_cnblogs.extract_body(page_html)
    post_id = fetch_cnblogs.article_id(url)
    # 目录创建走原生 API + 多候选降级：UI 子进程继承沙箱环境时，
    # pathlib.Path.mkdir 会抛 WinError 5，不能让它阻断抓取。
    out = ensure_dir(article_dir / post_id, "articles", label="文章目录")
    article = {
        "schema": 1,
        "source": url,
        "post_id": post_id,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "title": title,
        "body_html": body_html,
        "stats": _stats(body_html),
        "enhanced": {"title": title, "abstract": "", "provider": "rule"},
    }
    path = out / "article.json"
    native_write(path, json.dumps(article, ensure_ascii=False, indent=2))
    try:
        native_write(out / "body.html", body_html)
    except OSError as exc:
        print(f"  [警告] body.html 落盘失败（{exc}），不影响同步", flush=True)
    article["path"] = str(path)
    return article


def load_article(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_article(article: dict) -> None:
    path = Path(article["path"])
    payload = {k: v for k, v in article.items() if k != "path"}
    try:
        native_write(path, json.dumps(payload, ensure_ascii=False, indent=2))
    except OSError as exc:
        # LLM 增强后的回写失败也不阻断同步：发布脚本已通过环境变量复用正文。
        print(f"  [警告] article.json 增强回写失败（{exc}），不影响同步", flush=True)
