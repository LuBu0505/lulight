"""离线验证：代码块样式收敛修复（不启动浏览器）。

检查 clean() 输出是否在代码块之后插入收敛锚点、代码行是否保留等宽样式、
以及 split_html_chunks 分块边界是否会以代码块结尾。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from bs4 import BeautifulSoup  # noqa: E402
from _blogsync_input import canonical_for  # noqa: E402
from fetch_cnblogs import extract_body, fetch, sanitize  # noqa: E402
from wechat_clean import CODE_BOX_MARK, clean  # noqa: E402
from wechat_sync import RESET_ANCHOR_HTML, _ends_with_code_box, split_html_chunks  # noqa: E402


def is_box(node):
    if CODE_BOX_MARK in (node.get("style") or ""):
        return True
    return any(CODE_BOX_MARK in (c.get("style") or "") for c in node.find_all(True))


def main():
    urls = [
        "https://www.cnblogs.com/lulight/p/24026796",
        "https://www.cnblogs.com/lulight/p/24070368",
    ]
    for url in urls:
        canon = canonical_for(url)
        if canon:
            body_html = canon["body_html"]
        else:
            body_html = sanitize(extract_body(fetch(url)), url)
        print("=" * 25, url, "canonical", bool(canon), "raw", len(body_html))
        html = clean(body_html, url)
        soup = BeautifulSoup(html, "lxml")
        wrapper = soup.find("section")
        kids = [x for x in wrapper.children if getattr(x, "name", None)]
        anchors = html.count("background-color: transparent")
        boxes = [k for k in kids if is_box(k)]
        print(f"html len {len(html)} top blocks {len(kids)} anchors {anchors} code boxes {len(boxes)}")
        for i, k in enumerate(kids):
            if is_box(k):
                nxt = k.find_next_sibling()
                ok = ("background-color: transparent" in ((nxt.get("style") or "") if getattr(nxt, "name", None) else ""))
                print(f"  block{i} <{k.name}> CODEBOX next=<{nxt.name if getattr(nxt, 'name', None) else '-'}> anchor_ok={ok}")
                assert ok, "代码块之后缺少收敛锚点"
        for b in wrapper.find_all("section"):
            if CODE_BOX_MARK in (b.get("style") or ""):
                ps = b.find_all("p")
                st = ps[0].get("style") or ""
                print(f"  code lines {len(ps)} monospace={'monospace' in st}")
                assert "monospace" in st, "代码行等宽样式被覆盖"
                break
        chunks = split_html_chunks(html, 2500)
        chunks = [c + (RESET_ANCHOR_HTML if _ends_with_code_box(c) else "") for c in chunks]
        print("chunks", len(chunks))
        for i, c in enumerate(chunks, 1):
            print(f"  chunk{i} len={len(c)} ends_box={_ends_with_code_box(c)} "
                  f"ends_anchor={c.rstrip().endswith('&nbsp;</p>')}")
            assert not _ends_with_code_box(c), "分块以代码块结尾且未收敛"
    print("OK: 代码块样式收敛修复离线验证通过")


if __name__ == "__main__":
    main()
