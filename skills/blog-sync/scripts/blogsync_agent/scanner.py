"""博客园新文章扫描。

公开列表页抓取 + 本地 seen 账本 + harness 发布账本三重去重。
首次运行只做播种，不把历史文章当成新文章批量发出去。
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime

from blogsync.fsutil import native_mkdir, native_write
from blogsync.state import SUCCESS, key_for, load_state

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LINK_RE = re.compile(
    r'<a[^>]*class="[^"]*postTitle2[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.I | re.S,
)


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _strip_tags(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def fetch_list(blog_name: str, max_pages: int = 2) -> list[dict]:
    found: dict[str, dict] = {}
    for page in range(1, max(1, max_pages) + 1):
        list_url = f"https://www.cnblogs.com/{blog_name}/default.html?page={page}"
        try:
            page_html = _fetch(list_url)
        except Exception as exc:
            print(f"  [警告] 列表页抓取失败 {list_url}: {exc}", flush=True)
            continue
        for match in LINK_RE.finditer(page_html):
            url = urllib.parse.urljoin(list_url, match.group(1))
            pid_match = re.search(r"/p/(\d+)", url)
            if not pid_match:
                continue
            post_id = pid_match.group(1)
            found.setdefault(
                post_id,
                {
                    "post_id": post_id,
                    "url": url,
                    "title": _strip_tags(match.group(2)),
                    "source_page": page,
                },
            )
    return sorted(found.values(), key=lambda x: int(x["post_id"]), reverse=True)


def _load_seen(path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_seen(path, seen: dict) -> None:
    native_mkdir(path.parent, parents=True)
    native_write(path, json.dumps(seen, ensure_ascii=False, indent=2))


def _published_keys(state_path) -> set[str]:
    ledger = load_state(state_path)
    keys = set()
    for rec in ledger.get("records", {}).values():
        platforms = rec.get("platforms") or {}
        if any((entry or {}).get("status") in SUCCESS for entry in platforms.values()):
            keys.add(key_for(str(rec.get("source") or "")))
    return keys


def discover(agent_cfg: dict, harness_cfg: dict) -> list[dict]:
    """返回尚未处理的新文章；首次运行只播种。"""
    seen_path = agent_cfg["seen_path"]
    articles = fetch_list(agent_cfg["blog_name"], int(agent_cfg.get("max_pages", 2)))
    seen = _load_seen(seen_path)
    if seen is None:
        seed = {a["post_id"]: datetime.now().strftime("%Y-%m-%d %H:%M:%S") for a in articles}
        _save_seen(seen_path, seed)
        print(f"  首次运行：已把 {len(seed)} 篇历史文章标记为已见，不触发同步。", flush=True)
        return []

    published = _published_keys(agent_cfg["_state_path"])
    new = [
        a
        for a in articles
        if a["post_id"] not in seen and key_for(a["url"]) not in published
    ]
    return new[: max(1, int(agent_cfg.get("limit", 1)))]


def mark_seen(agent_cfg: dict, post_ids: list[str]) -> None:
    seen = _load_seen(agent_cfg["seen_path"]) or {}
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for pid in post_ids:
        seen[pid] = stamp
    _save_seen(agent_cfg["seen_path"], seen)
