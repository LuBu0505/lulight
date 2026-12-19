"""
浏览器管理器

基于 Playwright 实现浏览器自动化：
1. 复用已有Chrome登录态（通过user-data-dir）
2. 登录状态检测
3. 登录失败时弹出浏览器窗口供用户手动登录
4. 各平台编辑器自动化操作（填写标题、内容、上传图片、点击发布）
"""

import os
import re
import time
import logging
import asyncio
from typing import Dict, Optional, List

logger = logging.getLogger(__name__)


# 各平台的编辑器URL和关键页面元素
PLATFORM_EDITOR_CONFIG = {
    "zhihu": {
        "name": "知乎",
        "write_url": "https://zhuanlan.zhihu.com/write",
        "login_check_url": "https://www.zhihu.com/",
        "login_indicator": ".AppHeader-userAvatar",  # 登录后显示的用户头像
        "title_selector": ".WriteIndex-titleInput input",
        "content_selector": ".WriteIndex-content .public-DraftEditor-root",
        "publish_selector": ".WriteIndex-submitButton",
        "content_type": "html",  # 知乎使用HTML内容
    },
    "jianshu": {
        "name": "简书",
        "write_url": "https://www.jianshu.com/writer",
        "login_check_url": "https://www.jianshu.com/",
        "login_indicator": ".avatar",  # 用户头像
        "title_selector": ".article-title",
        "content_selector": ".ace_text-input",
        "publish_selector": ".publish-btn",
        "content_type": "markdown",
    },
    "51cto": {
        "name": "51CTO",
        "write_url": "https://blog.51cto.com/write",
        "login_check_url": "https://home.51cto.com/",
        "login_indicator": ".user-info",
        "title_selector": "#title",
        "content_selector": ".ace_text-input",
        "publish_selector": ".btn-publish",
        "content_type": "markdown",
    },
    "wechat": {
        "name": "微信公众号",
        "write_url": "https://mp.weixin.qq.com/",
        "login_check_url": "https://mp.weixin.qq.com/",
        "login_indicator": ".weui-desktop-header__avatar",
        "title_selector": "#title",
        "content_selector": "#edui1_body_container",
        "publish_selector": ".publishBtn",
        "content_type": "html",
    },
    "aliyun": {
        "name": "阿里云开发者",
        "write_url": "https://developer.aliyun.com/ask/write",
        "login_check_url": "https://developer.aliyun.com/",
        "login_indicator": ".user-avatar",
        "title_selector": "#title",
        "content_selector": ".ace_text-input",
        "publish_selector": ".submit-btn",
        "content_type": "markdown",
    },
    "csdn": {
        "name": "CSDN",
        "write_url": "https://mp.csdn.net/mp_blog/creation/editor",
        "login_check_url": "https://www.csdn.net/",
        "login_indicator": ".toolbar-btn-pc",
        "title_selector": ".article-bar-title input",
        "content_selector": "#editor .ace_text-input",
        "publish_selector": ".btn-publish",
        "content_type": "markdown",
    },
}


class BrowserManager:
    """Playwright浏览器管理器"""

    def __init__(self, config: Dict):
        self.config = config
        browser_cfg = config.get("browser", {})
        # 兼容两种配置键：data_dir（config.yaml 实际使用）与 chrome_user_data_dir（旧版）
        raw_data_dir = browser_cfg.get("data_dir", "") or browser_cfg.get("chrome_user_data_dir", "")
        if raw_data_dir and not os.path.isabs(raw_data_dir):
            raw_data_dir = os.path.abspath(
                os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), raw_data_dir)
            )
        self.chrome_user_data_dir = raw_data_dir
        self.headless = config.get("browser", {}).get("headless", False)
        self.timeout = config.get("browser", {}).get("timeout", 30) * 1000
        self._browser = None
        self._context = None
        self._playwright = None

    async def init_browser(self):
        """初始化浏览器"""
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()

        # 使用已有Chrome登录态
        if self.chrome_user_data_dir and os.path.exists(self.chrome_user_data_dir):
            logger.info(f"复用Chrome登录态: {self.chrome_user_data_dir}")
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=self.chrome_user_data_dir,
                headless=self.headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
                viewport={"width": 1280, "height": 800},
            )
            self._browser = self._context.browser
        else:
            logger.info("使用全新浏览器上下文（需要手动登录各平台）")
            self._browser = await self._playwright.chromium.launch(
                headless=self.headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            self._context = await self._browser.new_context(
                viewport={"width": 1280, "height": 800},
            )

    async def close_browser(self):
        """关闭浏览器"""
        if self._context:
            await self._context.close()
        if self._browser and not self.chrome_user_data_dir:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def check_login(self, platform: str) -> bool:
        """检测是否已登录指定平台

        通过访问平台首页，检查登录指示元素是否存在来判断
        """
        pconfig = PLATFORM_EDITOR_CONFIG.get(platform)
        if not pconfig:
            return False

        page = await self._context.new_page()
        try:
            await page.goto(pconfig["login_check_url"], timeout=self.timeout)
            await page.wait_for_timeout(2000)

            # 检查登录指示元素
            indicator = pconfig["login_indicator"]
            try:
                element = await page.query_selector(indicator)
                if element:
                    logger.info(f"[{pconfig['name']}] 已登录")
                    return True
            except Exception:
                pass

            pname = pconfig["name"]
            logger.warning(f"[{pname}] 未登录，需要手动登录")
            return False

        except Exception as e:
            logger.error(f"检测登录状态失败 [{platform}]: {e}")
            return False
        finally:
            await page.close()

    async def prompt_login(self, platform: str) -> bool:
        """弹出浏览器窗口供用户手动登录

        流程：
        1. 打开平台登录页面
        2. 等待用户手动登录
        3. 检测登录成功后继续
        """
        pconfig = PLATFORM_EDITOR_CONFIG.get(platform)
        if not pconfig:
            return False

        pname = pconfig["name"]
        logger.info(f"请手动登录 [{pname}]，浏览器窗口已打开...")

        # 确保浏览器可见（headless=False）
        page = await self._context.new_page()
        await page.goto(pconfig["login_check_url"], timeout=self.timeout)

        # 等待登录指示元素出现（最多等待5分钟）
        max_wait = 300  # 5分钟
        check_interval = 5  # 每5秒检查一次
        waited = 0

        while waited < max_wait:
            await page.wait_for_timeout(check_interval * 1000)
            waited += check_interval

            try:
                element = await page.query_selector(pconfig["login_indicator"])
                if element:
                    pname = pconfig["name"]
                    logger.info(f"[{pname}] 登录成功！")
                    await page.close()
                    return True
            except Exception:
                pass

            logger.debug(f"等待登录... ({waited}/{max_wait}秒)")

        pname = pconfig["name"]
        logger.error(f"登录超时 [{pname}]")
        await page.close()
        return False

    async def publish_article(
        self, platform: str, title: str, content: str,
        draft_mode: bool = True, categories: List[str] = [],
    ) -> bool:
        """通过浏览器自动化发布文章到指定平台

        流程：
        1. 打开平台编辑器页面
        2. 填写标题
        3. 填写内容
        4. 上传图片（如果有）
        5. 设置分类/标签
        6. 点击发布/保存草稿
        """
        pconfig = PLATFORM_EDITOR_CONFIG.get(platform)
        if not pconfig:
            logger.error(f"不支持的平台: {platform}")
            return False

        # 先确保已登录
        is_logged_in = await self.check_login(platform)
        if not is_logged_in:
            is_logged_in = await self.prompt_login(platform)
            if not is_logged_in:
                return False

        page = await self._context.new_page()
        try:
            # 打开编辑器
            await page.goto(pconfig["write_url"], timeout=self.timeout)
            await page.wait_for_timeout(2000)

            # 填写标题
            title_el = await page.query_selector(pconfig["title_selector"])
            if title_el:
                await title_el.fill(title)
                await page.wait_for_timeout(1000)

            # 填写内容
            # 不同平台的内容填充方式不同
            if pconfig["content_type"] == "markdown":
                await self._fill_markdown_content(page, pconfig, content)
            else:
                await self._fill_html_content(page, pconfig, content)

            await page.wait_for_timeout(2000)

            # 设置分类/标签（如果支持）
            if categories and platform in {"csdn", "51cto", "aliyun"}:
                await self._set_categories(page, platform, categories)

            # 点击发布或保存草稿
            if draft_mode:
                # 保存为草稿
                await self._save_draft(page, platform, pconfig)
            else:
                # 直接发布
                publish_el = await page.query_selector(pconfig["publish_selector"])
                if publish_el:
                    await publish_el.click()
                    await page.wait_for_timeout(3000)

            pname = pconfig["name"]
            logger.info(f"文章发布成功 [{pname}] - 草稿模式: {draft_mode}")
            return True

        except Exception as e:
            logger.error(f"发布文章失败 [{platform}]: {e}")
            return False
        finally:
            await page.close()

    async def _fill_markdown_content(self, page, pconfig, content: str):
        """填充Markdown内容到编辑器

        大多数平台使用ACE编辑器或类似的Markdown编辑器
        """
        # 对于ACE编辑器，需要通过JavaScript设置内容
        content_el = await page.query_selector(pconfig["content_selector"])

        if content_el:
            # 尝试直接输入
            try:
                await content_el.click()
                await page.keyboard.type(content, delay=10)
            except Exception:
                # ACE编辑器可能需要通过JS API设置
                await page.evaluate(
                    """(content) => {
                        const editor = ace.edit('editor');
                        if (editor) editor.setValue(content);
                    }""",
                    content,
                )
        else:
            # 尝试通过JavaScript API直接设置ACE编辑器内容
            try:
                await page.evaluate(
                    """(content) => {
                        const editor = ace.edit('editor');
                        if (editor) {
                            editor.setValue(content);
                            editor.clearSelection();
                        }
                    }""",
                    content,
                )
            except Exception as e:
                logger.warning(f"Markdown内容填充失败，尝试clipboard方式: {e}")
                # 备用方案：通过clipboard粘贴
                await page.evaluate(
                    """(content) => {
                        navigator.clipboard.writeText(content);
                    }""",
                    content,
                )
                # Ctrl+A → Ctrl+V 粘贴
                await page.keyboard.press("Control+a")
                await page.keyboard.press("Control+v")

    async def _fill_html_content(self, page, pconfig, content: str):
        """填充HTML内容到富文本编辑器（知乎、微信公众号）"""
        # 知乎和微信公众号使用富文本编辑器
        # 通过clipboard粘贴HTML内容
        content_el = await page.query_selector(pconfig["content_selector"])
        if content_el:
            await content_el.click()
            await page.wait_for_timeout(500)

            # 使用clipboard API粘贴HTML
            await page.evaluate(
                """(html) => {
                    const blob = new Blob([html], {type: 'text/html'});
                    const item = new ClipboardItem({'text/html': blob});
                    navigator.clipboard.write([item]);
                }""",
                content,
            )
            await page.keyboard.press("Control+v")
            await page.wait_for_timeout(2000)

    async def _set_categories(self, page, platform, categories):
        """设置文章分类/标签"""
        # 各平台的分类设置方式不同，需要针对性实现
        # CSDN有标签输入框
        if platform == "csdn":
            try:
                tag_input = await page.query_selector(".tag-input input")
                if tag_input:
                    for cat in categories[:3]:  # CSDN最多5个标签
                        await tag_input.fill(cat)
                        await page.keyboard.press("Enter")
                        await page.wait_for_timeout(500)
            except Exception as e:
                logger.warning(f"设置CSDN标签失败: {e}")

    async def _save_draft(self, page, platform, pconfig):
        """保存草稿（而非直接发布）"""
        # 大多数平台有"保存草稿"按钮
        draft_selectors = {
            "zhihu": ".WriteIndex-saveDraftButton",
            "jianshu": ".save-btn",
            "51cto": ".btn-save",
            "wechat": ".saveBtn",
            "aliyun": ".save-btn",
            "csdn": ".btn-draft",
        }

        selector = draft_selectors.get(platform, pconfig.get("publish_selector"))
        draft_el = await page.query_selector(selector)
        if draft_el:
            await draft_el.click()
            await page.wait_for_timeout(3000)
        else:
            logger.warning(f"未找到草稿保存按钮 [{platform}]")

    async def upload_image_via_editor(self, platform: str, local_path: str) -> Optional[str]:
        """通过编辑器上传图片，返回图片在新平台的URL

        流程：
        1. 打开编辑器页面
        2. 找到图片上传按钮
        3. 上传图片文件
        4. 获取上传后的图片URL
        """
        pconfig = PLATFORM_EDITOR_CONFIG.get(platform)
        if not pconfig:
            return None

        page = await self._context.new_page()
        try:
            await page.goto(pconfig["write_url"], timeout=self.timeout)
            await page.wait_for_timeout(2000)

            # 查找图片上传按钮/区域
            upload_selectors = [
                "input[type='file']",  # 文件上传input
                ".image-upload-btn",
                ".upload-img-btn",
                "[data-action='upload-image']",
            ]

            upload_input = None
            for selector in upload_selectors:
                upload_input = await page.query_selector(selector)
                if upload_input:
                    break

            if not upload_input:
                logger.warning(f"未找到图片上传入口 [{platform}]")
                return None

            # 上传文件
            await upload_input.set_input_files(local_path)
            await page.wait_for_timeout(3000)

            # 获取上传后的图片URL
            # 通过检查编辑器中新插入的img标签获取URL
            img_elements = await page.query_selector_all("img[src*='http']")
            for img in img_elements:
                src = await img.get_attribute("src")
                if src and not src.startswith("data:"):
                    return src

            return None

        except Exception as e:
            logger.error(f"图片上传失败 [{platform}]: {e}")
            return None
        finally:
            await page.close()
