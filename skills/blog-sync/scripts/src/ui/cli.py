"""
CLI命令行界面

提供交互式命令行操作：
1. 选择要同步的文章
2. 选择目标平台
3. 一键同步到多个平台
4. 查看同步状态
"""

import os
import sys
import asyncio
import logging
from typing import Dict, List, Optional

import yaml
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.prompt import Prompt, Confirm
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.logging import RichHandler

from src.core.article_fetcher import CnblogsFetcher, Article
from src.core.format_converter import FormatConverter
from src.core.image_handler import ImageHandler
from src.browser.browser_manager import BrowserManager
from src.platforms import get_adapter, list_platforms, PLATFORM_ADAPTERS

console = Console()
logger = logging.getLogger(__name__)


def load_config(config_path: str) -> Dict:
    """加载配置文件"""
    if not os.path.exists(config_path):
        console.print(f"[yellow]配置文件不存在: {config_path}[/yellow]")
        console.print("[yellow]请先编辑 config/config.yaml[/yellow]")
        return {}

    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def setup_logging(log_level: str = "INFO"):
    """配置日志输出"""
    logging.basicConfig(
        level=log_level,
        format="%(message)s",
        handlers=[RichHandler(console=console, rich_tracebacks=True)],
    )


class SyncBlogCLI:
    """博客同步命令行界面"""

    def __init__(self, config_path: str = "config/config.yaml"):
        self.config_path = config_path
        self.config = load_config(config_path)
        self.fetcher = None
        self.converter = FormatConverter()
        self.image_handler = ImageHandler()
        self.browser_manager = None
        self.articles: List[Article] = []

    def init_fetcher(self) -> bool:
        """初始化博客园文章获取器"""
        cnblogs_config = self.config.get("cnblogs", {})
        blog_name = cnblogs_config.get("blog_name", "")
        username = cnblogs_config.get("username", "")
        password = cnblogs_config.get("password", "")

        if not blog_name:
            blog_name = Prompt.ask("[bold]请输入博客园用户名[/bold]")
            cnblogs_config["blog_name"] = blog_name

        if not username:
            username = Prompt.ask("[bold]请输入博客园登录用户名[/bold]")
            cnblogs_config["username"] = username

        if not password:
            password = Prompt.ask("[bold]请输入博客园密码[/bold]", password=True)
            cnblogs_config["password"] = password

        try:
            self.fetcher = CnblogsFetcher(blog_name, username, password)
            # 测试连接
            info = self.fetcher.get_blog_info()
            if info:
                console.print(f"[green]连接博客园成功！博客名: {info.get('blogName', blog_name)}[/green]")
                return True
            else:
                console.print("[yellow]连接博客园成功，但未获取到博客信息[/yellow]")
                return True
        except Exception as e:
            console.print(f"[red]连接博客园失败: {e}[/red]")
            return False

    def fetch_articles(self, count: int = 20) -> List[Article]:
        """获取博客文章列表"""
        if not self.fetcher:
            if not self.init_fetcher():
                return []

        console.print(f"\n[bold]正在获取最近 {count} 篇文章...[/bold]")
        try:
            self.articles = self.fetcher.get_recent_posts(count)
            return self.articles
        except Exception as e:
            console.print(f"[red]获取文章列表失败: {e}[/red]")
            return []

    def show_articles(self):
        """展示文章列表供用户选择"""
        if not self.articles:
            console.print("[yellow]暂无文章，请先获取[/yellow]")
            return

        table = Table(title="博客园文章列表", show_lines=True)
        table.add_column("序号", style="cyan", width=4)
        table.add_column("标题", style="bold", min_width=30)
        table.add_column("分类", style="green", max_width=20)
        table.add_column("日期", style="dim", width=12)
        table.add_column("图片数", style="yellow", width=4)
        table.add_column("GIF数", style="red", width=4)

        for i, article in enumerate(self.articles):
            cats = ", ".join(article.categories[:3]) if article.categories else "无"
            date = article.date_created[:10] if article.date_created else "未知"
            table.add_row(
                str(i + 1),
                article.title,
                cats,
                date,
                str(len(article.images)),
                str(len(article.gifs)),
            )

        console.print(table)

    def select_articles(self) -> List[Article]:
        """让用户选择要同步的文章"""
        self.show_articles()
        choices = Prompt.ask(
            "[bold]请选择要同步的文章序号[/bold]（多选用逗号分隔，如 1,3,5；输入 all 同步全部）",
            default="1",
        )

        if choices.lower() == "all":
            return self.articles

        selected = []
        for idx_str in choices.split(","):
            try:
                idx = int(idx_str.strip()) - 1
                if 0 <= idx < len(self.articles):
                    selected.append(self.articles[idx])
            except ValueError:
                console.print(f"[red]无效序号: {idx_str}[/red]")

        return selected

    def select_platforms(self) -> List[str]:
        """让用户选择目标平台"""
        platform_config = self.config.get("platforms", {})

        table = Table(title="目标平台")
        table.add_column("序号", style="cyan", width=4)
        table.add_column("平台", style="bold")
        table.add_column("格式类型", style="green")
        table.add_column("支持GIF", style="yellow")
        table.add_column("已启用", style="dim")

        for i, (pid, adapter_cls) in enumerate(PLATFORM_ADAPTERS.items()):
            adapter = adapter_cls()
            enabled = platform_config.get(pid, True)
            table.add_row(
                str(i + 1),
                adapter.platform_name,
                adapter.get_format_type(),
                "是" if adapter.supports_gif() else "否",
                "是" if enabled else "否",
            )

        console.print(table)

        choices = Prompt.ask(
            "[bold]请选择目标平台序号[/bold]（多选用逗号分隔，如 1,2,3；输入 all 同步全部）",
            default="all",
        )

        available = list_platforms()

        if choices.lower() == "all":
            # 返回所有已启用的平台
            enabled_platforms = [p for p in available if platform_config.get(p, True)]
            return enabled_platforms

        selected = []
        for idx_str in choices.split(","):
            try:
                idx = int(idx_str.strip()) - 1
                if 0 <= idx < len(available):
                    selected.append(available[idx])
            except ValueError:
                console.print(f"[red]无效序号: {idx_str}[/red]")

        return selected

    async def sync_article_to_platform(
        self, article: Article, platform: str, draft_mode: bool = True
    ) -> Dict:
        """同步单篇文章到指定平台"""
        # 1. 格式转换
        platform_format = self.converter.get_platform_format(platform)
        if not platform_format:
            return {"success": False, "error": f"不支持的平台格式: {platform}"}

        # 2. 图片处理（如果配置了自动上传图片）
        images_map = {}
        upload_images = self.config.get("sync", {}).get("upload_images", True)

        if upload_images and (article.images or article.gifs):
            all_media = article.images + article.gifs
            # 先下载图片到本地
            referer = article.permalink or f"https://www.cnblogs.com/{self.config.get('cnblogs', {}).get('blog_name', '')}"
            self.image_handler.download_images(all_media, referer=referer)
            # 上传到平台图床
            if self.browser_manager and platform != "github":
                images_map = self.image_handler.upload_to_platform(
                    platform, all_media, self.browser_manager
                )
            elif platform == "github":
                images_map = self.image_handler.upload_to_platform(
                    platform, all_media
                )

        # 3. 格式转换
        try:
            content = self.converter.convert(
                markdown=article.markdown,
                platform=platform,
                title=article.title,
                categories=article.categories,
                date_created=article.date_created,
                images_map=images_map,
            )
        except Exception as e:
            return {"success": False, "error": f"格式转换失败: {e}"}

        # 4. 发布到平台
        adapter_kwargs = {}
        if platform == "github":
            github_config = self.config.get("github", {})
            adapter_kwargs = {
                "token": github_config.get("token", ""),
                "repo": github_config.get("repo", ""),
                "branch": github_config.get("branch", "main"),
                "path": github_config.get("path", "posts"),
            }

        adapter = get_adapter(platform, **adapter_kwargs)

        try:
            result = await adapter.publish(
                title=article.title,
                content=content,
                draft_mode=draft_mode,
                categories=article.categories,
                browser_manager=self.browser_manager,
            )
            return result
        except Exception as e:
            return {"success": False, "error": f"发布失败: {e}"}

    async def sync_articles(
        self, articles: List[Article], platforms: List[str], draft_mode: bool = True
    ) -> List[Dict]:
        """同步多篇文章到多个平台"""
        # 初始化浏览器
        browser_config = self.config
        self.browser_manager = BrowserManager(browser_config)
        await self.browser_manager.init_browser()

        results = []

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            for article in articles:
                for platform in platforms:
                    task = progress.add_task(
                        f"同步 [{article.title[:20]}] → {PLATFORM_ADAPTERS[platform]().platform_name}",
                        total=None,
                    )

                    result = await self.sync_article_to_platform(
                        article, platform, draft_mode
                    )
                    results.append(result)

                    # 显示结果
                    if result.get("success"):
                        console.print(
                            f"  [green]✓ {result.get('message', '成功')}[/green]"
                        )
                    else:
                        console.print(
                            f"  [red]✗ {result.get('error', '失败')}[/red]"
                        )

                    progress.remove_task(task)

        # 关闭浏览器
        await self.browser_manager.close_browser()
        return results

    def show_results(self, results: List[Dict]):
        """展示同步结果"""
        success_count = sum(1 for r in results if r.get("success"))
        fail_count = len(results) - success_count

        table = Table(title="同步结果汇总")
        table.add_column("平台", style="bold")
        table.add_column("状态", style="green")
        table.add_column("信息", max_width=40)

        for r in results:
            status = "成功" if r.get("success") else "失败"
            style = "green" if r.get("success") else "red"
            msg = r.get("message", r.get("error", ""))
            table.add_row(r.get("platform", "未知"), f"[{style}]{status}[/{style}]", msg)

        console.print(table)
        console.print(
            f"\n[bold]总计: {len(results)} 项 | [green]成功: {success_count}[/green] | [red]失败: {fail_count}[/red][/bold]"
        )

    async def run(self):
        """运行主流程"""
        console.print(Panel.fit(
            "[bold cyan]博客多平台同步工具[/bold cyan]\n"
            "从博客园同步文章到知乎、简书、51CTO、GitHub Pages、微信公众号、阿里云开发者、CSDN",
            title="Sync-blog",
            border_style="cyan",
        ))

        # 1. 初始化并获取文章
        count = Prompt.ask("[bold]获取文章数量[/bold]", default="20")
        articles = self.fetch_articles(int(count))
        if not articles:
            console.print("[red]没有可同步的文章[/red]")
            return

        # 2. 选择文章
        selected_articles = self.select_articles()
        if not selected_articles:
            console.print("[red]未选择任何文章[/red]")
            return

        # 3. 选择平台
        selected_platforms = self.select_platforms()
        if not selected_platforms:
            console.print("[red]未选择任何平台[/red]")
            return

        # 4. 确认草稿模式
        draft_mode_config = self.config.get("sync", {}).get("draft_mode", True)
        draft_mode = Confirm.ask(
            "[bold]是否以草稿模式发布？[/bold]（建议先保存为草稿确认后再正式发布）",
            default=draft_mode_config,
        )

        # 5. 确认同步
        console.print(f"\n[bold]准备同步 {len(selected_articles)} 篇文章到 {len(selected_platforms)} 个平台[/bold]")
        if not Confirm.ask("[bold]确认开始同步？[/bold]", default=True):
            console.print("[yellow]已取消[/yellow]")
            return

        # 6. 执行同步
        results = await self.sync_articles(
            selected_articles, selected_platforms, draft_mode
        )

        # 7. 展示结果
        self.show_results(results)


def main():
    """主入口函数"""
    setup_logging()
    cli = SyncBlogCLI()
    asyncio.run(cli.run())


if __name__ == "__main__":
    main()
