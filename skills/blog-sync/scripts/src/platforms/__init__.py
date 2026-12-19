"""平台适配器模块

统一注册所有平台适配器，提供便捷的获取方式。
"""

from .base import BasePlatformAdapter
from .zhihu import ZhihuAdapter
from .jianshu import JianshuAdapter
from .cto51 import Cto51Adapter
from .github import GitHubAdapter
from .wechat import WechatAdapter
from .aliyun import AliyunAdapter
from .csdn import CsdnAdapter

# 平台适配器注册表
PLATFORM_ADAPTERS = {
    "zhihu": ZhihuAdapter,
    "jianshu": JianshuAdapter,
    "51cto": Cto51Adapter,
    "github": GitHubAdapter,
    "wechat": WechatAdapter,
    "aliyun": AliyunAdapter,
    "csdn": CsdnAdapter,
}


def get_adapter(platform: str, **kwargs) -> BasePlatformAdapter:
    """获取指定平台的适配器实例

    Args:
        platform: 平台ID
        **kwargs: 适配器初始化参数（如GitHub的token、repo等）

    Returns:
        平台适配器实例
    """
    adapter_cls = PLATFORM_ADAPTERS.get(platform)
    if not adapter_cls:
        raise ValueError(f"不支持的平台: {platform}")
    return adapter_cls(**kwargs)


def list_platforms() -> list:
    """列出所有支持的平台ID"""
    return list(PLATFORM_ADAPTERS.keys())

