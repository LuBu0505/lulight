"""
平台适配器基类

定义所有平台适配器的统一接口，确保各平台实现一致的操作流程。
"""

import logging
from abc import ABC, abstractmethod
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class BasePlatformAdapter(ABC):
    """平台适配器基类"""

    def __init__(self, platform_id: str, platform_name: str):
        self.platform_id = platform_id
        self.platform_name = platform_name

    @abstractmethod
    async def publish(
        self,
        title: str,
        content: str,
        draft_mode: bool = True,
        categories: List[str] = [],
        tags: List[str] = [],
        browser_manager=None,
    ) -> Dict:
        """发布文章到平台

        Args:
            title: 文章标题
            content: 格式转换后的内容
            draft_mode: 是否为草稿模式
            categories: 分类列表
            tags: 标签列表
            browser_manager: 浏览器管理器

        Returns:
            发布结果，包含状态和URL等信息
        """
        pass

    @abstractmethod
    def get_format_type(self) -> str:
        """获取该平台需要的格式类型"""
        pass

    @abstractmethod
    def supports_gif(self) -> bool:
        """是否支持GIF动图"""
        pass

    def get_platform_info(self) -> Dict:
        """获取平台基本信息"""
        return {
            "id": self.platform_id,
            "name": self.platform_name,
            "format_type": self.get_format_type(),
            "supports_gif": self.supports_gif(),
        }
