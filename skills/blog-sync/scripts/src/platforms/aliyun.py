"""
阿里云开发者社区平台适配器

阿里云开发者社区文章发布：
- 支持Markdown编辑器
- 内容格式为Markdown
- 支持GIF动图
- 通过浏览器自动化发布
"""

import logging
from typing import Dict, List

from .base import BasePlatformAdapter

logger = logging.getLogger(__name__)


class AliyunAdapter(BasePlatformAdapter):
    """阿里云开发者社区平台适配器"""

    def __init__(self):
        super().__init__("aliyun", "阿里云开发者社区")

    def get_format_type(self) -> str:
        return "markdown"

    def supports_gif(self) -> bool:
        return True

    async def publish(
        self, title: str, content: str, draft_mode: bool = True,
        categories: List[str] = [], tags: List[str] = [],
        browser_manager=None,
    ) -> Dict:
        """通过浏览器自动化发布到阿里云开发者社区"""
        if not browser_manager:
            return {"success": False, "error": "需要浏览器管理器"}

        result = await browser_manager.publish_article(
            platform="aliyun",
            title=title,
            content=content,
            draft_mode=draft_mode,
            categories=categories,
        )

        if result:
            return {
                "success": True,
                "platform": self.platform_name,
                "draft": draft_mode,
                "message": f"文章已{'保存为草稿' if draft_mode else '发布'}到阿里云开发者社区",
            }
        else:
            return {
                "success": False,
                "platform": self.platform_name,
                "error": "发布失败",
            }
