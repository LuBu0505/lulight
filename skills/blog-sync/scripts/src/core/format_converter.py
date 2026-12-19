"""
格式转换引擎

将统一的 Markdown 内容转换为各平台特有的格式。
各平台对 Markdown/HTML 的支持程度不同，需要针对性处理。

平台格式特点：
- 知乎：支持富文本HTML，代码块有特殊样式，不支持标准Markdown发布
- 简书：原生支持Markdown，直接发布Markdown即可
- 51CTO：支持Markdown编辑器
- GitHub Pages：原生Markdown（Jekyll/Hugo格式）
- 微信公众号：需要内联CSS的HTML，不支持Markdown，GIF不显示
- 阿里云开发者：支持Markdown编辑器
- CSDN：支持Markdown编辑器
"""

import re
import copy
import logging
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass

import mistune
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


# 平台格式类型枚举
MARKDOWN = "markdown"
RICH_HTML = "rich_html"
INLINE_CSS_HTML = "inline_css_html"
JEKYLL_MD = "jekyll_md"


@dataclass
class PlatformFormat:
    """平台格式定义"""
    name: str
    format_type: str  # markdown / rich_html / inline_css_html / jekyll_md
    supports_code_highlight: bool
    supports_gif: bool
    supports_blockquote: bool
    code_block_style: str  # fenced / indented / html_tag
    image_style: str  # markdown_img / html_img / inline_html
    quote_style: str  # markdown_quote / html_blockquote


# 各平台的格式定义
PLATFORM_FORMATS: Dict[str, PlatformFormat] = {
    "zhihu": PlatformFormat(
        name="知乎",
        format_type=RICH_HTML,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="html_tag",
        image_style="html_img",
        quote_style="html_blockquote",
    ),
    "jianshu": PlatformFormat(
        name="简书",
        format_type=MARKDOWN,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="fenced",
        image_style="markdown_img",
        quote_style="markdown_quote",
    ),
    "51cto": PlatformFormat(
        name="51CTO",
        format_type=MARKDOWN,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="fenced",
        image_style="markdown_img",
        quote_style="markdown_quote",
    ),
    "github": PlatformFormat(
        name="GitHub Pages",
        format_type=JEKYLL_MD,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="fenced",
        image_style="markdown_img",
        quote_style="markdown_quote",
    ),
    "wechat": PlatformFormat(
        name="微信公众号",
        format_type=INLINE_CSS_HTML,
        supports_code_highlight=True,
        supports_gif=False,  # 微信公众号不支持GIF动图
        supports_blockquote=True,
        code_block_style="inline_css",
        image_style="html_img",
        quote_style="inline_css",
    ),
    "aliyun": PlatformFormat(
        name="阿里云开发者",
        format_type=MARKDOWN,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="fenced",
        image_style="markdown_img",
        quote_style="markdown_quote",
    ),
    "csdn": PlatformFormat(
        name="CSDN",
        format_type=MARKDOWN,
        supports_code_highlight=True,
        supports_gif=True,
        supports_blockquote=True,
        code_block_style="fenced",
        image_style="markdown_img",
        quote_style="markdown_quote",
    ),
}


class FormatConverter:
    """格式转换引擎"""

    def __init__(self):
        self._md_renderer = mistune.create_markdown()
        self._platform_formats = PLATFORM_FORMATS

    def convert(
        self,
        markdown: str,
        platform: str,
        title: str = "",
        categories: List[str] = [],
        date_created: str = "",
        images_map: Dict[str, str] = None,  # 原图URL → 新平台图床URL
    ) -> str:
        """将Markdown转换为指定平台格式

        Args:
            markdown: 源Markdown内容
            platform: 目标平台ID
            title: 文章标题
            categories: 分类列表
            date_created: 创建日期
            images_map: 图片URL映射（原图→新图床URL）

        Returns:
            转换后的平台格式内容
        """
        pf = self._platform_formats.get(platform)
        if not pf:
            raise ValueError(f"不支持的平台: {platform}")

        # 先替换图片URL（如果有映射）
        content = markdown
        if images_map:
            content = self._replace_image_urls(content, images_map, pf)

        # GIF处理：微信公众号不支持GIF，转为静态图提示
        if not pf.supports_gif:
            content = self._handle_gif_for_wechat(content)

        # 根据平台格式类型进行转换
        if pf.format_type == MARKDOWN:
            return self._convert_to_markdown(content, pf)
        elif pf.format_type == RICH_HTML:
            return self._convert_to_rich_html(content, pf, title)
        elif pf.format_type == INLINE_CSS_HTML:
            return self._convert_to_inline_css_html(content, pf, title)
        elif pf.format_type == JEKYLL_MD:
            return self._convert_to_jekyll(content, pf, title, categories, date_created)
        else:
            raise ValueError(f"未知格式类型: {pf.format_type}")

    def _replace_image_urls(
        self, content: str, images_map: Dict[str, str], pf: PlatformFormat
    ) -> str:
        """替换Markdown中的图片URL"""
        for old_url, new_url in images_map.items():
            content = content.replace(old_url, new_url)
        return content

    def _handle_gif_for_wechat(self, content: str) -> str:
        """微信公众号GIF处理：将GIF图片替换为提示文字+静态帧"""
        # 匹配Markdown图片语法中的GIF
        pattern = r"!\[([^\]]*)\]\(([^)]+\.gif[^)]*)\)"
        def replace_gif(match):
            alt_text = match.group(1)
            gif_url = match.group(2)
            return f"[动图] {alt_text}（微信公众号不支持GIF动图，请前往原文查看：{gif_url}）"
        content = re.sub(pattern, replace_gif, content)
        return content

    def _convert_to_markdown(self, content: str, pf: PlatformFormat) -> str:
        """转换为标准Markdown格式（简书、51CTO、CSDN、阿里云）"""
        # 这些平台原生支持Markdown，基本无需转换
        # 但需要确保代码块格式正确
        content = self._normalize_code_blocks(content, pf.code_block_style)
        return content

    def _convert_to_rich_html(
        self, content: str, pf: PlatformFormat, title: str = ""
    ) -> str:
        """转换为知乎富文本HTML格式

        知乎的HTML格式特点：
        - 代码块使用 <pre><code class="language-xxx"> 格式
        - 图片使用 <img src="..." class="origin_image zh-lightbox-thumb">
        - 引用使用知乎特有的 <blockquote> 样式
        """
        # 先用mistune转为HTML
        html = self._md_renderer(content)

        # 知乎特有的HTML后处理
        soup = BeautifulSoup(html, "lxml")

        # 处理代码块：知乎需要 <pre><code class="language-xxx">
        for pre in soup.find_all("pre"):
            code = pre.find("code")
            if code:
                # mistune 已生成 <code class="language-xxx">
                # 知乎需要额外添加 data-language 属性
                classes = code.get("class", [])
                lang = ""
                for cls in classes:
                    if cls.startswith("language-"):
                        lang = cls.replace("language-", "")
                        break
                if lang:
                    code["data-language"] = lang

        # 处理图片：知乎需要特殊class
        for img in soup.find_all("img"):
            img["class"] = "origin_image zh-lightbox-thumb lazy"
            img["data-original"] = img.get("src", "")

        # 处理引用块
        for bq in soup.find_all("blockquote"):
            bq["class"] = "quote"

        # 添加标题（如果需要）
        result = str(soup)
        if title:
            result = f"<h2>{title}</h2>\n{result}"

        return result

    def _convert_to_inline_css_html(
        self, content: str, pf: PlatformFormat, title: str = ""
    ) -> str:
        """转换为微信公众号内联CSS HTML格式

        微信公众号的HTML格式特点：
        - 所有样式必须内联（不支持<style>标签）
        - 代码块需要自定义样式（深色背景+圆角）
        - 引用块需要自定义样式
        - 图片宽度需要限制
        - 不支持GIF动图
        """
        # 先转为基础HTML
        html = self._md_renderer(content)
        soup = BeautifulSoup(html, "lxml")

        # 代码块样式：深色背景 + 圆角 + 适当内边距
        CODE_BLOCK_STYLE = (
            "background-color: #2d2d2d; color: #f8f8f2; "
            "border-radius: 6px; padding: 16px; "
            "font-family: 'Courier New', Consolas, monospace; "
            "font-size: 14px; line-height: 1.6; "
            "overflow-x: auto; white-space: pre; "
            "margin: 16px 0;"
        )
        INLINE_CODE_STYLE = (
            "background-color: #f0f0f0; color: #c7254e; "
            "padding: 2px 6px; border-radius: 3px; "
            "font-family: 'Courier New', Consolas, monospace; "
            "font-size: 90%;"
        )

        # 处理代码块
        for pre in soup.find_all("pre"):
            pre["style"] = CODE_BLOCK_STYLE
            code = pre.find("code")
            if code:
                code.unwrap()  # 移除<code>标签，内容直接在<pre>中

        # 处理内联代码
        for code in soup.find_all("code"):
            if code.parent.name != "pre":  # 非代码块内的inline code
                code["style"] = INLINE_CODE_STYLE

        # 引用块样式
        QUOTE_STYLE = (
            "border-left: 4px solid #d0d0d0; "
            "padding: 10px 16px; margin: 16px 0; "
            "background-color: #f7f7f7; color: #666; "
            "font-size: 15px;"
        )
        for bq in soup.find_all("blockquote"):
            bq["style"] = QUOTE_STYLE

        # 图片样式：居中 + 最大宽度限制
        IMG_STYLE = (
            "max-width: 100%; display: block; "
            "margin: 16px auto; border-radius: 4px;"
        )
        for img in soup.find_all("img"):
            img["style"] = IMG_STYLE

        # 段落样式
        P_STYLE = "font-size: 16px; line-height: 1.8; color: #333; margin: 12px 0;"
        for p in soup.find_all("p"):
            p["style"] = P_STYLE

        # 标题样式
        H_STYLE_MAP = {
            "h1": "font-size: 24px; font-weight: bold; color: #1a1a1a; margin: 24px 0 12px;",
            "h2": "font-size: 20px; font-weight: bold; color: #1a1a1a; margin: 20px 0 10px;",
            "h3": "font-size: 18px; font-weight: bold; color: #1a1a1a; margin: 16px 0 8px;",
            "h4": "font-size: 16px; font-weight: bold; color: #1a1a1a; margin: 14px 0 6px;",
        }
        for tag, style in H_STYLE_MAP.items():
            for h in soup.find_all(tag):
                h["style"] = style

        # 链接样式
        A_STYLE = "color: #576b95; text-decoration: none;"
        for a in soup.find_all("a"):
            a["style"] = A_STYLE

        # 构建完整HTML（微信需要的包裹结构）
        wrapper_style = (
            "max-width: 640px; margin: 0 auto; "
            "padding: 20px; font-family: -apple-system, BlinkMacSystemFont, "
            "'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;"
        )
        body = soup.find("body") or soup
        inner = body.decode_contents() if body.name == "body" else str(soup)

        result = f'<section style="{wrapper_style}">\n{inner}\n</section>'

        if title:
            title_style = (
                "font-size: 26px; font-weight: bold; "
                "color: #1a1a1a; text-align: center; "
                "margin-bottom: 24px; line-height: 1.4;"
            )
            result = f'<h1 style="{title_style}">{title}</h1>\n{result}'

        return result

    def _convert_to_jekyll(
        self, content: str, pf: PlatformFormat,
        title: str, categories: List[str], date_created: str
    ) -> str:
        """转换为Jekyll/Hugo格式的Markdown文件

        添加front matter元数据头：
        ---
        title: 文章标题
        date: 2024-01-01
        categories: [Python, AI]
        ---
        """
        # 格式化日期
        date_str = date_created
        if not date_str:
            from datetime import datetime
            date_str = datetime.now().strftime("%Y-%m-%d")

        # 构建front matter
        front_matter = "---\n"
        front_matter += f"title: \"{title}\"\n"
        front_matter += f"date: {date_str}\n"
        if categories:
            cats_str = ", ".join(categories)
            front_matter += f"categories: [{cats_str}]\n"
        front_matter += "---\n\n"

        return front_matter + content

    def _normalize_code_blocks(self, content: str, style: str) -> str:
        """规范化代码块格式

        确保所有代码块使用统一的fenced格式：
        ```language
        code
        ```
        """
        if style == "fenced":
            # 确保代码块前后有空行
            content = re.sub(r"\n```", "\n\n```", content)
            content = re.sub(r"```\n(?!\n)", "```\n\n", content)
        return content

    def get_platform_format(self, platform: str) -> PlatformFormat:
        """获取平台格式定义"""
        return self._platform_formats.get(platform)

    def list_platforms(self) -> List[str]:
        """列出所有支持的平台"""
        return list(self._platform_formats.keys())
