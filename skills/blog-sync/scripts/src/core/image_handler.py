"""
图片处理器

负责：
1. 从博客园文章中下载所有图片（包括GIF）
2. 上传图片到各平台图床
3. 构建原图URL → 新平台URL的映射表
"""

import os
import re
import logging
import hashlib
import tempfile
from typing import Dict, List, Tuple, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# 图片下载缓存目录
DEFAULT_CACHE_DIR = os.path.join(tempfile.gettempdir(), "sync_blog_images")


class ImageHandler:
    """图片处理器：下载、缓存、上传到各平台图床"""

    def __init__(self, cache_dir: str = DEFAULT_CACHE_DIR):
        self.cache_dir = cache_dir
        os.makedirs(self.cache_dir, exist_ok=True)
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        # URL → 本地文件路径映射（下载缓存）
        self._download_cache: Dict[str, str] = {}
        # 原图URL → 新平台URL映射
        self._url_map: Dict[str, Dict[str, str]] = {}

    def download_images(
        self, image_urls: List[str], referer: str = ""
    ) -> Dict[str, str]:
        """下载所有图片到本地缓存

        Args:
            image_urls: 图片URL列表
            referer: HTTP Referer头（防盗链）

        Returns:
            URL → 本地文件路径映射
        """
        if referer:
            self._session.headers["Referer"] = referer

        result = {}
        for url in image_urls:
            if url in self._download_cache:
                result[url] = self._download_cache[url]
                continue

            try:
                local_path = self._download_single(url)
                if local_path:
                    self._download_cache[url] = local_path
                    result[url] = local_path
                    logger.debug(f"下载图片成功: {url} → {local_path}")
            except Exception as e:
                logger.warning(f"下载图片失败: {url}, 错误: {e}")

        return result

    def _download_single(self, url: str) -> Optional[str]:
        """下载单张图片到本地缓存"""
        try:
            # 生成本地文件名（基于URL的hash，保留原始扩展名）
            parsed = urlparse(url)
            ext = os.path.splitext(parsed.path)[1]
            if not ext or ext not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"}:
                ext = ".png"  # 默认扩展名

            filename = hashlib.md5(url.encode()).hexdigest()[:12] + ext
            local_path = os.path.join(self.cache_dir, filename)

            # 如果已存在缓存，直接使用
            if os.path.exists(local_path):
                return local_path

            # 下载图片
            response = self._session.get(url, timeout=30, stream=True)
            response.raise_for_status()

            with open(local_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)

            return local_path

        except requests.RequestException as e:
            logger.warning(f"下载图片请求失败: {url}, {e}")
            return None

    def upload_to_platform(
        self, platform: str, image_urls: List[str],
        browser_manager=None
    ) -> Dict[str, str]:
        """上传图片到指定平台图床

        Args:
            platform: 目标平台ID
            image_urls: 需要上传的原图URL列表
            browser_manager: 浏览器管理器（Playwright上传需要）

        Returns:
            原图URL → 新平台URL映射
        """
        if platform not in self._url_map:
            self._url_map[platform] = {}

        platform_map = self._url_map[platform]

        for url in image_urls:
            if url in platform_map:
                continue  # 已上传过

            local_path = self._download_cache.get(url)
            if not local_path or not os.path.exists(local_path):
                logger.warning(f"图片本地缓存不存在，先下载: {url}")
                local_path = self._download_single(url)
                if not local_path:
                    continue
                self._download_cache[url] = local_path

            # 根据平台选择上传方式
            try:
                new_url = self._upload_by_platform(platform, local_path, browser_manager)
                if new_url:
                    platform_map[url] = new_url
                    logger.info(f"上传图片成功 [{platform}]: {url} → {new_url}")
            except Exception as e:
                logger.error(f"上传图片到 {platform} 失败: {url}, {e}")

        return platform_map

    def _upload_by_platform(
        self, platform: str, local_path: str, browser_manager=None
    ) -> Optional[str]:
        """根据平台选择合适的图片上传方式"""
        uploaders = {
            "zhihu": self._upload_to_zhihu,
            "jianshu": self._upload_to_jianshu,
            "51cto": self._upload_to_51cto,
            "github": self._upload_to_github,
            "wechat": self._upload_to_wechat,
            "aliyun": self._upload_to_aliyun,
            "csdn": self._upload_to_csdn,
        }

        uploader = uploaders.get(platform)
        if not uploader:
            logger.warning(f"不支持的平台图片上传: {platform}")
            return None

        # GitHub使用Git API上传，其他平台通过浏览器自动化上传
        if platform == "github":
            return uploader(local_path)
        elif browser_manager:
            return uploader(local_path, browser_manager)
        else:
            logger.warning(f"需要浏览器管理器才能上传图片到 {platform}")
            return None

    def _upload_to_zhihu(self, local_path: str, bm) -> Optional[str]:
        """通过知乎编辑器上传图片"""
        # 知乎编辑器有图片上传接口，通过浏览器自动化实现
        # 流程：打开知乎草稿 → 粘贴/拖拽图片 → 获取返回URL
        return bm.upload_image_via_editor("zhihu", local_path)

    def _upload_to_jianshu(self, local_path: str, bm) -> Optional[str]:
        """通过简书编辑器上传图片"""
        return bm.upload_image_via_editor("jianshu", local_path)

    def _upload_to_51cto(self, local_path: str, bm) -> Optional[str]:
        """通过51CTO编辑器上传图片"""
        return bm.upload_image_via_editor("51cto", local_path)

    def _upload_to_github(self, local_path: str) -> Optional[str]:
        """通过GitHub API上传图片到仓库的images目录"""
        # GitHub图片上传通过Git API实现，不需要浏览器
        # 图片上传到仓库的 assets/images/ 目录，引用路径为相对路径
        # 需要外部提供 GitHub token 和 repo 信息
        # TODO: 实现GitHub API图片上传
        logger.warning("GitHub图片上传尚未实现，将使用相对路径引用")
        filename = os.path.basename(local_path)
        return f"/assets/images/{filename}"

    def _upload_to_wechat(self, local_path: str, bm) -> Optional[str]:
        """通过微信公众号编辑器上传图片"""
        return bm.upload_image_via_editor("wechat", local_path)

    def _upload_to_aliyun(self, local_path: str, bm) -> Optional[str]:
        """通过阿里云开发者社区编辑器上传图片"""
        return bm.upload_image_via_editor("aliyun", local_path)

    def _upload_to_csdn(self, local_path: str, bm) -> Optional[str]:
        """通过CSDN编辑器上传图片"""
        return bm.upload_image_via_editor("csdn", local_path)

    def get_url_map(self, platform: str) -> Dict[str, str]:
        """获取指定平台的图片URL映射"""
        return self._url_map.get(platform, {})

    def clear_cache(self):
        """清理下载缓存"""
        for f in os.listdir(self.cache_dir):
            try:
                os.remove(os.path.join(self.cache_dir, f))
            except Exception:
                pass
        self._download_cache.clear()
