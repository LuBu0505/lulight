---
name: zhihu-publish
version: 3.0.0
description: 把博客园(cnblogs)文章抓取标题与正文、清理成知乎友好富文本、复用本机浏览器登录态发布到知乎个人文章栏（zhuanlan.zhihu.com/write）。当用户要求把博客园文章发布到知乎、同步到知乎专栏、或用知乎写作页发帖时使用。
author: WorkBuddy
agent_created: true
tags: [zhihu, cnblogs, publish, blog, playwright, sync]
---

# 博客园 → 知乎发布 Skill

把博客园文章按知乎排版发布到个人「文章」栏。基于 Playwright，复用工作区 `browser_data` 登录态。

**项目路径**: `C:\MyHomework\Study\Sync-blog`

## 何时用

- 用户给出博客园文章 URL，要求发布/同步到知乎
- 需要在知乎写作页发帖并保持代码块、引用、图片、标题层级

## 一条命令完成

```bash
cd C:/MyHomework/Study/Sync-blog
PY="C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 发布（默认）
$PY tools/zhihu_publish.py "https://www.cnblogs.com/lulight/p/文章ID"

# 先抓取+清理，只看结果不开浏览器（强烈建议新文章先用这个验证格式）
$PY tools/zhihu_publish.py "URL" --probe

# 只填内容不发布，自己在浏览器里确认后再点发布
$PY tools/zhihu_publish.py "URL" --draft
```

产物在 `outputs/zhihu_publish/<文章ID>.{html,json,-report.md}`。

## 完整流程

1. **抓取**: `CnblogsFetcher.fetch_article_by_url(url)` 取标题 + `#cnblogs_post_body` 正文 HTML（无需账号密码）。
2. **清理**: `clean_for_zhihu()` 转成知乎富文本（详见下方"关键优化"）。
3. **浏览器**: `BrowserManager(config)` 用 `browser_data/` 持久化登录态打开 `https://zhuanlan.zhihu.com/write`。
4. **填写**: 标题填入 `textarea[placeholder*="请输入标题"]`；正文用 `navigator.clipboard.write` 写 `text/html` 再 Ctrl+V 粘贴进 `[contenteditable="true"].public-DraftEditor-content`。
5. **发布**: 点击文本为「发布」的 button，轮询 URL 直到跳到 `/p/<id>` 文章页。
6. **验证**: 检查文章页 h1 与正文长度，写报告。

## 关键优化（实战踩坑总结，务必保持）

### 1. 图片：data-src 懒加载必须转 src
博客园图片是 `<img class="lazyload" data-src="...">`，只读 `src` 会**整批丢图**。清理时把 `data-src`/`data-original` 提升为 `src`，并删掉 `loading/style/class` 等属性。
**已验证**：用 `navigator.clipboard.write` + Ctrl+V 粘贴 HTML 后，知乎会自动把外链图转存到 `pic-private.zhihu.com` 图床，无需手动上传。（旧文档 `README_zhihu_sync.md` 说"知乎不接受外链图会丢弃"——那是 agent-browser 派发 ClipboardEvent 路线的结论，本 skill 的 Playwright 路线不成立，不要照搬。）

### 2. 字面 Markdown 会卡死发布（最坑）
若正文含字面的 `**加粗**` 或 `` `代码` ``，知乎发布时会弹「识别到特殊格式，是否将 Markdown 解析为正确格式 / 确认并解析」确认框，导致发布卡在 `/edit` 页、显示"发布中..."很久也不成功。
**解法**：清理阶段就把字面 Markdown 转成真富文本 `<strong>` / `<code>`。脚本里 `INLINE_TOKEN` + `_inline_md_to_tags()` 已实现，并**跳过 pre/code 内部文本**（否则会破坏代码块里的反引号和星号，如 JS 模板字符串、表格里的 `*************Demo`）。
脚本还带兜底：发布后轮询检测到"确认并解析"就点击它再重发。

### 3. 当前知乎选择器（旧的已失效）
| 元素 | 选择器 |
|------|--------|
| 标题框 | `textarea[placeholder*="请输入标题"]` |
| 正文编辑器 | `[contenteditable="true"].public-DraftEditor-content` |
| 发布按钮 | button 文本 `发布` |

**登录检测**不要用旧头像选择器 `.AppHeader-userAvatar`（已失效，会误判未登录）。改为：打开写作页后看标题框 `TITLE_SEL` 是否存在——能加载出编辑器即已登录。

### 4. 代码块
原文把 Azure CLI 命令塞在 `<blockquote><p>...<strong>参数</strong>...</p></blockquote>` 里，要转成 `<pre><code class="language-bash">`。提取文本用 `get_text(strip=False)` 以保留 `--` 连字符和空格（`strip=True` 会把参数间空格吃掉）。

### 5. 标题层级自适应
原文 h1 用作章节标题。取所有标题的最小层级 `min_level`，映射到 h2 起步（`new = min(orig - min_level + 2, 4)`），并去掉 `id/class` 属性。这样无论原文从 h1 还是 h2 开始都正确。

### 6. Playwright 事件循环
一次 Python 进程内只能用**一次** `asyncio.run` 管理浏览器。多次 run 会导致 `BrowserContext.close: 'NoneType' object has no attribute 'send'` 报错。所有异步操作收敛到单个 `async_run()`。

### 7. 发布成功标志
- URL 跳到 `https://zhuanlan.zhihu.com/p/<id>` 且**不含 `/edit`**（`?just_published=2` 也是好信号）
- 文章页 `h1` 与标题一致、`.Post-RichTextContainer` 正文长度正常
- 若停在 `/edit` 且"发布中..."超过 20 秒，就是被确认框/校验拦住——回编辑页检查，或按第 2 点处理

**坑：反爬 40362 导致已发布却判 unknown（2026-12-15 /p/23983140）**
- 现象：脚本点发布后 URL 停在 `/p/<id>/edit` 轮询 80 秒不离开，判定 `unknown`；但文章其实已发布。
- 根因：短时间高频访问触发知乎 40362「请求异常，暂时限制访问」，发布后加载文章页被拦截，URL 回退停在 `/edit`。编辑页还显示「Markdown 语法输入中 / 刚刚·草稿」误导。
- 判定：再次点编辑页的「发布」，若 URL 变为 `/p/<id>?just_published=2` 即**已发布成功**；40362 是紧接着加载文章页的反爬，不影响发布动作。
- 处理：遇到停在 `/edit` 的 unknown，不要立刻判定失败/重发。用同 profile 打开编辑页再点一次「发布」，看是否出现 `just_published`；出现即记为 published 并更正报告 URL（去掉 `/edit`）。批量发布时控制节奏，避免连续请求触发 40362。

### 8. 配置键兼容
`config/config.yaml` 用 `browser.data_dir`（相对路径 `browser_data`）。`BrowserManager` 已修为兼容 `data_dir` 和旧 `chrome_user_data_dir`，并把相对路径转绝对路径。

### 9. 标题超过 100 字会静默卡住发布（很隐蔽）
博客园标题常含大量英文和括号，容易超过知乎 **100 字上限**。此时页面提示「标题格式不正确」，发布按钮 **disabled**，点不动也不报错——表现为"未找到发布按钮"或"发布后停在 /edit"。
**解法**：脚本 `fit_title()` 自动在标点处截断到 100 字内；若要保留特定关键词，用 `--title` 手动指定合规标题：
```bash
$PY tools/zhihu_publish.py "URL" --title "自定义合规标题（<=100字）"
```
发布前可用 `--probe` 看脚本打印的标题长度提示。

### 10. 正文含链接时弹出「编辑链接」浮层
粘贴带链接的正文后，Draft.js 可能选中链接弹出浮层（页面出现"访问链接/编辑链接/取消链接/展示为卡片"）。`click_by_text` 的精确文本比对会因零宽字符 `\u200b` 和浮层遮挡失败。
**解法**：脚本已改用 Playwright `button:has-text('发布')` 定位器，并有 JS `click()` 兜底；按钮文本比对前用 `_clean_btn_text()` 去掉零宽字符。

### 11. 博客园编辑器属性残留（2026-12-01 /p/23842968 优化）
博客园正文会带 `<span style="color: rgba(0,0,0,1)">`、`<p class="code-line" data-line="32" dir="auto">` 等**编辑器残留属性**。知乎渲染时会忽略它们（正文显示正常），但会污染富文本 HTML，个别情况 style 还可能覆盖知乎主题色；「参考资料」区还会出现非法嵌套 `<p><p>…</p><p>…</p></p>`（Draft.js 对非法嵌套处理不稳定）。
**解法**：`clean_for_zhihu()` 末尾统一按白名单清属性（只保留 a 的 href、img 的 src/alt、code 的 class），空 span 拆包，嵌套 p 用 `unwrap()` 拍平。优化后 probe 统计：`style=/code-line/data-line/dir=/class=` 全部为 0，嵌套 p 为 0，正文 HTML 从 3762→3335 字符，正文显示不变。已验证。

### 12. browser_data 被占用导致启动失败
若报 `TargetClosedError` 且浏览器日志含中文"另一个进程已打开该会话"，说明 `browser_data` 被旧 `zhihu_sync.py`（agent-browser 路线）遗留的 Chrome 进程锁住。清理方式（只针对本项目 profile，不影响日常 Chrome）：
```powershell
Get-CimInstance Win32_Process -Filter "name='chrome.exe'" |
  Where-Object { $_.CommandLine -like '*Sync-blog*browser_data*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```
清理后重跑即可。

## 与旧工具的关系

| 文件 | 路线 | 状态 |
|------|------|------|
| `tools/zhihu_publish.py` | Playwright + browser_data | **本 skill 主用，已验证** |
| `tools/zhihu_sync.py` | agent-browser (`npm i -g agent-browser`) | 旧工具，架构不同；其"图片会丢"结论不适用于本路线 |
| `src/platforms/zhihu.py` + `src/browser/browser_manager.py` | 底层适配器/浏览器管理 | 被本 skill 复用 |

旧的用户级 skill `blog-7platform-sync` 中知乎部分信息（MetaWeblog API、头像登录检测、配置键）已过时，涉及知乎时以本 skill 为准。

## 已发布记录（示例）

| 源文章 ID | 知乎文章 |
|-----------|----------|
| 23645772 | https://zhuanlan.zhihu.com/p/2107956874452780494 |
| 23697408 | https://zhuanlan.zhihu.com/p/2107955433877119475 |
| 23740679 | https://zhuanlan.zhihu.com/p/2107958553625498885 |
| 23783276 | https://zhuanlan.zhihu.com/p/2109052329064392565 （原标题 106 字超限，用 `--title` 指定 94 字合规标题） |
| 23842968 | https://zhuanlan.zhihu.com/p/2111191763264221649 | 1903 字、2 图、6 标题、9 内联 code；本次优化清除编辑器属性残留与嵌套 p |
| 23875507 | https://zhuanlan.zhihu.com/p/2112485010125215449 | 4945 字、2 图、9 标题、3 表格（知乎原生 table 保留）；属性清理后 style/code-line/嵌套p 全部为 0 |
| 23909790 | https://zhuanlan.zhihu.com/p/2113732695234711997 | 3335 字、1 图、9 标题、2 代码块；65 字标题无需截断 |
| 23950792 | https://zhuanlan.zhihu.com/p/2115051938827998181 | 3116 字、4 图、7 标题、2 代码块；76 字标题无需截断 |
