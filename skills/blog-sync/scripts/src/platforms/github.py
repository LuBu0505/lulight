"""
GitHub Pages平台适配器

GitHub Pages文章发布：
- 使用Jekyll/Hugo格式的Markdown
- 通过Git API推送文章文件到仓库
- 支持GIF动图（仓库内存储）
- 不需要浏览器自动化，使用GitHub API
"""

import os
import base64
import logging
import requests
from typing import Dict, List, Optional

from .base import BasePlatformAdapter

logger = logging.getLogger(__name__)


class GitHubAdapter(BasePlatformAdapter):
    """GitHub Pages平台适配器"""

    GITHUB_API = "https://api.github.com"

    def __init__(self, token: str = "", repo: str = "", branch: str = "main", path: str = "posts"):
        super().__init__("github", "GitHub Pages")
        self.token = token
        self.repo = repo  # 格式: username/repo
        self.branch = branch
        self.path = path
        self._session = requests.Session()
        if token:
            self._session.headers["Authorization"] = f"token {token}"
        self._session.headers["Accept"] = "application/vnd.github.v3+json"

    def get_format_type(self) -> str:
        return "jekyll_md"

    def supports_gif(self) -> bool:
        return True

    async def publish(
        self, title: str, content: str, draft_mode: bool = True,
        categories: List[str] = [], tags: List[str] = [],
        browser_manager=None,
    ) -> Dict:
        """通过GitHub API推送文章文件"""
        if not self.token or not self.repo:
            return {"success": False, "error": "需要配置GitHub token和repo"}

        # 生成文件名（基于标题）
        filename = self._generate_filename(title)
        file_path = f"{self.path}/{filename}"

        # 如果是草稿，添加draft标记
        if draft_mode:
            # 在front matter中添加draft: true
            if content.startswith("---"):
                content = content.replace("---\n", "---\ndraft: true\n", 1)
            else:
                content = f"---\ndraft: true\n---\n\n{content}"

        # GitHub API: 创建或更新文件
        api_url = f"{self.GITHUB_API}/repos/{self.repo}/contents/{file_path}"

        # 检查文件是否已存在
        existing_sha = None
        try:
            resp = self._session.get(
                f"{api_url}?ref={self.branch}", timeout=10
            )
            if resp.status_code == 200:
                existing_sha = resp.json().get("sha")
        except Exception:
            pass

        # 上传文件
        file_content = base64.b64encode(content.encode("utf-8")).decode("utf-8")
        commit_msg = f"Add blog post: {title}"

        payload = {
            "message": commit_msg,
            "content": file_content,
            "branch": self.branch,
        }
        if existing_sha:
            payload["sha"] = existing_sha

        try:
            resp = self._session.put(api_url, json=payload, timeout=30)
            if resp.status_code in {200, 201}:
                data = resp.json()
                commit_url = data.get("commit", {}).get("html_url", "")
                return {
                    "success": True,
                    "platform": self.platform_name,
                    "draft": draft_mode,
                    "url": commit_url,
                    "message": f"文章已推送到GitHub Pages ({self.repo})",
                }
            else:
                error_msg = resp.json().get("message", "未知错误")
                return {"success": False, "error": f"GitHub API错误: {error_msg}"}
        except Exception as e:
            return {"success": False, "error": f"GitHub推送失败: {e}"}

    def _generate_filename(self, title: str) -> str:
        """根据标题生成文件名"""
        # 简化标题：去除特殊字符，转为小写
        slug = title.lower()
        slug = slug.replace(" ", "-")
        # 只保留字母、数字和连字符
        slug = "".join(c for c in slug if c.isalnum() or c == "-")
        slug = slug.strip("-")
        if not slug:
            slug = "post"
        return f"{slug}.md"

    async def upload_image(self, local_path: str) -> Optional[str]:
        """上传图片到GitHub仓库的assets/images目录"""
        if not self.token or not self.repo:
            return None

        filename = os.path.basename(local_path)
        img_path = f"assets/images/{filename}"
        api_url = f"{self.GITHUB_API}/repos/{self.repo}/contents/{img_path}"

        with open(local_path, "rb") as f:
            content_b64 = base64.b64encode(f.read()).decode("utf-8")

        payload = {
            "message": f"Add image: {filename}",
            "content": content_b64,
            "branch": self.branch,
        }

        try:
            resp = self._session.put(api_url, json=payload, timeout=30)
            if resp.status_code in {200, 201}:
                return f"/assets/images/{filename}"
        except Exception as e:
            logger.error(f"GitHub图片上传失败: {e}")

        return None
