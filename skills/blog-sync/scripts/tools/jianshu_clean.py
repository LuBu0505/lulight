"""博客园 HTML → 简书 Markdown 格式引擎。

简书写作页正文是 Markdown 编辑器（textarea#arthur-editor），因此把博客园
富文本 HTML 无损转成 Markdown：代码块、内联代码、标题、引用、列表、分割线
与链接都要保留。简书图片支持外链 Markdown 语法，平台会自行转存。

复用 aliyun_clean 的转换核心，标题层级按简书习惯微调（正文从 h2 起，
与阿里云一致；文章标题由标题框单独提供）。

用法:
    from jianshu_clean import clean
    markdown, stats = clean(html_fragment)
"""

from __future__ import annotations

from aliyun_clean import clean as _clean


def clean(body_html: str) -> tuple[str, dict]:
    """转换博客园正文 HTML 为简书 Markdown，返回 (markdown, stats)。

    简书与阿里云同为 Markdown 编辑器，直接复用 aliyun_clean 的成熟转换：
    - data-src 懒加载图 → ![alt](url)
    - <pre><code> → fenced code block（保留语言标注）
    - 内联 code/strong/em/a/hr/表格/列表/引用 → Markdown
    - 字面特殊字符转义，避免误渲染
    """
    return _clean(body_html)
