"""
CSDN平台适配器

CSDN博客文章发布：
- 支持Markdown编辑器
- 内容格式为Markdown
- 支持GIF动图
- 通过浏览器自动化发布
- 需要设置标签和分类
"""

import logging
from typing import Dict, List

from .base import BasePlatformAdapter

logger = logging.getLogger(__name__)


class CsdnAdapter(BasePlatformAdapter):
    """CSDN平台适配器"""

    def __init__(self):
        super().__init__("csdn", "CSDN")

    def get_format_type(self) -> str:
        return "markdown"

    def supports_gif(self) -> bool:
        return True

    async def publish(
        self, title: str, content: str, draft_mode: bool = True,
        categories: List[str] = [], tags: List[str] = [],
        browser_manager=None,
    ) -> Dict:
        """通过浏览器自动化发布到CSDN"""
        if not browser_manager:
            return {"success": False, "error": "需要浏览器管理器"}

        result = await browser_manager.publish_article(
            platform="csdn",
            title=title,
            content=content,
            draft_mode=draft_mode,
            categories=categories + tags[:3],  # CSDN标签最多5个
        )

        if result:
            return {
                "success": True,
                "platform": self.platform_name,
                "draft": draft_mode,
                "message": f"文章已{'保存为草稿' if draft_mode else '发布'}到CSDN",
            }
        else:
            return {
                "success": False,
                "platform": self.platform_name,
                "error": "发布失败",
            }
