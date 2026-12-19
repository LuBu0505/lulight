"""
微信公众号平台适配器

微信公众号文章发布：
- 需要内联CSS的HTML格式
- 不支持GIF动图（转为提示文字）
- 通过浏览器自动化发布到微信公众号后台
- 图片需要上传到微信图床
"""

import logging
from typing import Dict, List

from .base import BasePlatformAdapter

logger = logging.getLogger(__name__)


class WechatAdapter(BasePlatformAdapter):
    """微信公众号平台适配器"""

    def __init__(self):
        super().__init__("wechat", "微信公众号")

    def get_format_type(self) -> str:
        return "inline_css_html"

    def supports_gif(self) -> bool:
        return False  # 微信公众号不支持GIF动图

    async def publish(
        self, title: str, content: str, draft_mode: bool = True,
        categories: List[str] = [], tags: List[str] = [],
        browser_manager=None,
    ) -> Dict:
        """通过浏览器自动化发布到微信公众号"""
        if not browser_manager:
            return {"success": False, "error": "需要浏览器管理器"}

        # 微信公众号需要在后台手动进入编辑器
        # 先导航到微信公众号管理页面
        result = await browser_manager.publish_article(
            platform="wechat",
            title=title,
            content=content,
            draft_mode=draft_mode,
        )

        if result:
            return {
                "success": True,
                "platform": self.platform_name,
                "draft": draft_mode,
                "message": f"文章已{'保存为草稿' if draft_mode else '发布'}到微信公众号",
            }
        else:
            return {
                "success": False,
                "platform": self.platform_name,
                "error": "发布失败，微信公众号需要通过后台管理页面操作",
            }
