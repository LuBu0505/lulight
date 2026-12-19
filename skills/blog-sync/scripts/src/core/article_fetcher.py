"""
博客园文章获取模块

从博客园(cnblogs)获取文章内容，无需账号密码。
公开博文直接通过WebFetch抓取HTML，再转换为Markdown。
"""

import re
import logging
from typing import List, Optional
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup
import html2text

logger = logging.getLogger(__name__)


@dataclass
class Article:
    """文章数据模型"""
    post_id: str = ""
    title: str = ""
    content_html: str = ""
    markdown: str = ""
    categories: List[str] = field(default_factory=list)
    date_created: str = ""
    permalink: str = ""
    author: str = ""
    images: List[str] = field(default_factory=list)
    gifs: List[str] = field(default_factory=list)


class CnblogsFetcher:
    """博客园公开博文获取器（无需账号密码）

    从博客园URL或文章列表页面抓取公开博文内容。
    通过HTTP请求获取HTML，再用html2text转换为Markdown。
    """

    BASE_URL = "https://www.cnblogs.com"

    def __init__(self, blog_name: str):
        """初始化

        Args:
            blog_name: 博客园用户名（URL路径中的用户名，如 lulight）
        """
        self.blog_name = blog_name
        self.blog_url = f"{self.BASE_URL}/{blog_name}"
        self._h2t = html2text.HTML2Text()
        self._configure_html2text()

    def _configure_html2text(self):
        """配置html2text转换器"""
        self._h2t.ignore_links = False
        self._h2t.ignore_images = False
        self._h2t.ignore_emphasis = False
        self._h2t.body_width = 0  # 不自动换行
        self._h2t.mark_code = True
        self._h2t.decode_errors = "ignore"
        self._h2t.images_to_alt = False
        self._h2t.protect_links = True
        self._h2t.wrap_links = False

    def fetch_article_by_url(self, url: str) -> Article:
        """从博客园URL直接获取文章（无需密码）

        Args:
            url: 博客园文章URL，如 https://www.cnblogs.com/lulight/p/20779387

        Returns:
            Article对象
        """
        # 提取文章ID
        match = re.search(r'/p/(\d+)', url)
        if not match:
            raise ValueError(f"Invalid cnblogs URL: {url}")

        post_id = match.group(1)
        logger.info(f"Fetching article from URL: {url}")

        # 通过HTTP请求获取文章HTML
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml",
        }
        response = requests.get(url, headers=headers, timeout=30)
        response.encoding = "utf-8"

        if response.status_code != 200:
            raise Exception(f"Failed to fetch article: HTTP {response.status_code}")

        soup = BeautifulSoup(response.text, "lxml")

        # 提取标题
        title_elem = soup.find("h1", class_="postTitle") or soup.find("a", class_="postTitle2")
        title = title_elem.get_text(strip=True) if title_elem else f"Article-{post_id}"

        # 提取正文HTML
        content_elem = soup.find("div", id="cnblogs_post_body")
        if not content_elem:
            raise Exception(f"Article content not found (post_body div missing)")

        content_html = str(content_elem)

        # 提取分类标签
        categories = []
        cat_elem = soup.find("div", class_="blogTags")
        if cat_elem:
            for tag in cat_elem.find_all("a"):
                categories.append(tag.get_text(strip=True))

        # 提取日期
        date_elem = soup.find("span", id="post-date") or soup.find("span", class_="post-date")
        date_created = date_elem.get_text(strip=True) if date_elem else ""

        # 转换HTML为Markdown
        markdown = self._html_to_markdown(content_html)

        # 提取图片URL列表
        images = []
        gifs = []
        for img in content_elem.find_all("img"):
            src = img.get("src", "")
            if src:
                if src.lower().endswith(".gif") or ".gif?" in src.lower():
                    gifs.append(src)
                else:
                    images.append(src)

        article = Article(
            post_id=post_id,
            title=title,
            content_html=content_html,
            markdown=markdown,
            categories=categories,
            date_created=date_created,
            permalink=url,
            author=self.blog_name,
            images=images,
            gifs=gifs,
        )

        logger.info(f"Article fetched: {title} | Images: {len(images)} | GIFs: {len(gifs)}")
        return article

    def fetch_article_list(self, page_num: int = 1) -> List[dict]:
        """获取博客园文章列表（无需密码）

        Args:
            page_num: 页码，从1开始

        Returns:
            文章摘要列表（包含title、url、date、categories）
        """
        list_url = f"{self.blog_url}/default.html?page={page_num}"
        logger.info(f"Fetching article list from: {list_url}")

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        response = requests.get(list_url, headers=headers, timeout=30)
        response.encoding = "utf-8"

        if response.status_code != 200:
            raise Exception(f"Failed to fetch list: HTTP {response.status_code}")

        soup = BeautifulSoup(response.text, "lxml")

        articles = []
        for post_item in soup.find_all("div", class_="postItem") or soup.find_all("article"):
            # 提取标题和URL
            title_link = post_item.find("a", class_="postTitle2") or post_item.find("h2")
            if title_link:
                a_tag = title_link if title_link.name == "a" else title_link.find("a")
                if a_tag:
                    title = a_tag.get_text(strip=True)
                    url = a_tag.get("href", "")
                    articles.append({"title": title, "url": url})

        # 备用方案：查找所有文章链接
        if not articles:
            for link in soup.find_all("a", class_="postTitle2"):
                title = link.get_text(strip=True)
                url = link.get("href", "")
                articles.append({"title": title, "url": url})

        logger.info(f"Found {len(articles)} articles on page {page_num}")
        return articles

    def _html_to_markdown(self, html_content: str) -> str:
        """将HTML转换为Markdown"""
        # 预处理代码块：保留语言标注
        html_content = self._preprocess_code_blocks(html_content)
        # 转换
        markdown = self._h2t.handle(html_content)
        # 后处理：清理多余空行
        markdown = self._postprocess_markdown(markdown)
        return markdown

    def _preprocess_code_blocks(self, html: str) -> str:
        """预处理HTML中的代码块，确保语言标注保留"""
        soup = BeautifulSoup(html, "lxml")

        # 处理 cnblogs 代码块格式
        for pre in soup.find_all("pre"):
            code = pre.find("code")
            if code:
                # 提取语言类名
                classes = code.get("class", [])
                lang = ""
                for cls in classes:
                    if cls.startswith("language-") or cls.startswith("hljs"):
                        lang = cls.replace("language-", "").replace("hljs ", "")
                        break

                # 替换为标准Markdown代码块
                code_text = code.get_text()
                pre.replace_with(f"\n\n```{lang}\n{code_text}\n```\n\n")

        return str(soup)

    def _postprocess_markdown(self, md: str) -> str:
        """后处理Markdown，清理格式问题"""
        # 清理连续空行（最多保留2个）
        md = re.sub(r'\n{4,}', '\n\n\n', md)
        # 修复html2text生成的代码块格式
        md = re.sub(r'```\s*\n\s*\n', '```\n', md)
        # 清理残留的HTML实体
        md = md.replace("&nbsp;", " ")
        md = md.replace("&amp;", "&")
        md = md.replace("&lt;", "<")
        md = md.replace("&gt;", ">")
        return md.strip()


def read_chrome_blog_bookmarks(bookmarks_path: str, folder_name: str = "Blog") -> dict:
    """从Chrome收藏夹Blog文件夹读取7平台写博客URL

    Args:
        bookmarks_path: Chrome Bookmarks文件路径
        folder_name: 收藏夹文件夹名（默认"Blog"）

    Returns:
        平台URL字典，如 {"csdn": "https://mp.csdn.net/...", "zhihu": "https://zhuanlan.zhihu.com/write", ...}
    """
    import json

    with open(bookmarks_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    def find_folder(node, name):
        if node.get("name") == name and node.get("type") == "folder":
            return node
        for child in node.get("children", []):
            result = find_folder(child, name)
            if result:
                return result
        return None

    # 在所有根节点中搜索
    blog_folder = None
    for root_key, root_node in data.get("roots", {}).items():
        if root_key == "checksum":
            continue
        bf = find_folder(root_node, folder_name)
        if bf:
            blog_folder = bf
            break

    if not blog_folder:
        logger.warning(f"Folder '{folder_name}' not found in Chrome bookmarks")
        return {}

    # 从收藏夹URL中识别平台
    platform_urls = {}
    url_keywords = {
        "csdn": ["csdn.net", "mp.csdn.net"],
        "zhihu": ["zhuanlan.zhihu.com", "zhihu.com/write"],
        "jianshu": ["jianshu.com/writer"],
        "51cto": ["51cto.com", "blog.51cto.com"],
        "aliyun": ["developer.aliyun.com/article"],
        "wechat": ["mp.weixin.qq.com"],
        "github": ["github.com"],
    }

    for child in blog_folder.get("children", []):
        url = child.get("url", "")
        name = child.get("name", "")
        for pid, keywords in url_keywords.items():
            for kw in keywords:
                if kw in url:
                    platform_urls[pid] = {
                        "name": name,
                        "url": url,
                    }
                    break

    logger.info(f"Read {len(platform_urls)} platform URLs from Chrome bookmarks")
    for pid, info in platform_urls.items():
        logger.info(f"  {pid}: {info['url']}")

    return platform_urls
