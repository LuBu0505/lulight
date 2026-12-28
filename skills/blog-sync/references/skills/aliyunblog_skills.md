---
name: aliyunblog_skills
version: 1.1.0
description: 把博客园(cnblogs)文章的标题与正文提取出来，转换成阿里云开发者社区友好 Markdown，复用本机浏览器登录态发布到个人博客空间（developer.aliyun.com/article/new）。未登录时打开可见浏览器等待人工登录，登录后自动继续；含摘要必填、代码块/表格/分割线保留、发布后读回校验。当用户要求把博客园文章发布/同步到阿里云开发者社区时使用。
author: WorkBuddy
agent_created: true
tags: [aliyun, developer.aliyun.com, cnblogs, markdown, publish, playwright, browser-automation]
---

# 博客园 → 阿里云开发者社区发布 Skill (v1.0)

**项目路径**: `C:\MyHomework\Study\Sync-blog`

不需要账号密码：博客园公开抓取；阿里云复用工作区 `browser_data` 的登录态。未登录时脚本会打开可见浏览器停在登录页，提示用户手动登录，登录成功后自动继续填入并发布。

## 一条命令

```bash
cd C:/MyHomework/Study/Sync-blog
PY="<带 yaml/bs4/playwright 的 Python 解释器>"

# 正式发布（默认）
PYTHONUTF8=1 $PY tools/aliyun_sync.py "https://www.cnblogs.com/lulight/p/<文章ID>"

# 只抓取+填写+截图，不保存不发布（新文章建议先跑）
PYTHONUTF8=1 $PY tools/aliyun_sync.py "<URL>" --fill-only

# 存为草稿
PYTHONUTF8=1 $PY tools/aliyun_sync.py "<URL>" --draft

# 覆盖标题 / 自定义等待登录时间
PYTHONUTF8=1 $PY tools/aliyun_sync.py "<URL>" --title "自定义标题" --login-wait 900

# 页面改版时先探测 DOM / 登录态
PYTHONUTF8=1 $PY tools/aliyun_probe.py --wait-login 900
```

`ALIYUN_PROFILE` 环境变量可覆盖默认 `browser_data`（profile 被其它进程锁死时指向副本）。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/aliyun_sync.py` | 主发布器：抓取 → 转换 → 登录等待 → 填写 → 校验闸门 → 发布/草稿 → 读回 |
| `tools/aliyun_clean.py` | 格式引擎：博客园 HTML → 阿里云 Markdown（代码块/表格/标题/链接/引用/hr） |
| `tools/aliyun_probe.py` | DOM 探针：dump 输入框、编辑器、按钮、下拉、控制台错误、截图，支持等待人工登录 |
| `tools/fetch_cnblogs.py` | 博客园公开文章抓取（标题 + `#cnblogs_post_body` 正文） |

## 写作页真实 DOM（2026-11-26 实测）

写作页：`https://developer.aliyun.com/article/new?spm=...#/`

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题 | `#title` / `input[placeholder="请填写标题"]` | 未见 `maxlength`；101 字可正常提交 |
| 正文 | `textarea.textarea` | **Markdown 编辑器**（左输入、右预览），不是 contenteditable 富文本 |
| 摘要 | `#abstractContent` | `maxlength="300"`，**发布时必填**，DOM 上无 `required` 属性 |
| 发布文章 | `button:has-text("发布文章")` / `.next-btn-primary` | 点击后弹确认框「确认 / 取消」 |
| 存为草稿 | `button:has-text("存为草稿")` | 会自动保存并显示「已于 HH:MM 保存了草稿」 |
| 免责声明 | `#agreeDisclaimer` | 默认已勾选 |
| 成功页 | `https://developer.aliyun.com/article/<id>` | 文章页显示「内容审核中，请耐心等待」 |

登录检测：跳到 `account.aliyun.com/login` 即未登录；编辑器页 `#title` 存在即已登录。

## 发布流程

1. `fetch_cnblogs.fetch()` + `extract_title()` + `extract_body()` 取标题与正文 HTML。
2. `aliyun_clean.clean()` 转 Markdown，并统计代码块/代码字符/表格/标题/链接/hr。
3. `make_abstract()` 从正文第一段生成 ≤200 字摘要（发布必填）。
4. Playwright 持久化上下文打开写作页；未登录则轮询等待人工登录（默认 900 秒）。
5. 填标题（`fill()` + 读回校验）、填正文（`fill()` + 长度比 ≥0.9 闸门）、填摘要。
6. 点「发布文章」→ 轮询 60 秒，自动点「确认」，检测跳转与「审核中」等关键字。
7. 读回文章页，`report.json` 记录标题、摘要、统计、发布前后状态、公开地址。

## 格式引擎规则

- 代码块：保留 `<pre><code>` 为 fenced Markdown，识别 `language-*` / `brush:*` / `lang-*` 语言标注。
- 表格：`<table>` → 标准 Markdown 表格，单元格内 `|` 转义为 `\|`。
- 标题：h1→h2、h2→h2、h3→h3（文章标题由标题框提供，正文从 h2 起）。
- 内联：`<code>`→反引号、`<strong>`→`**`、`<em>`→`*`、`<a>`→`[text](url)`、`<hr>`→`---`。
- 图片：`data-src`/`data-original` 提升为 `src` → `![alt](url)`；阿里云外链图会由平台转存。
- 原文里的字面 Markdown 特殊字符会被转义，避免误渲染。

## 关键坑（务必遵守）

1. **摘要必填**：不填 `#abstractContent`，点「发布文章」只会弹「请输入摘要」且 URL 不变；这是最隐蔽的失败点。
2. **正文是 textarea，不是富文本**：用 `fill()` 直接写 Markdown；纯 HTML 粘贴路线不适用。
3. **发布后是「审核中」**：`https://developer.aliyun.com/article/<id>` 页面提示审核中属正常，不是失败。
4. **会自动存草稿**：每次打开发布页并填写后，阿里云会定时自动保存草稿；发布成功后原草稿通常自动清理，收尾可在草稿箱核对。
5. **登录态在 `browser_data`**：登录一次后长期复用；若被其它进程锁死，用 `ALIYUN_PROFILE` 指向 profile 副本。
6. **确认框要自动点**：发布按钮后会出现「确认 / 取消」，不点确认则不会提交。
7. **标题 101 字可提交**：与知乎/51CTO 的 100 字上限不同，阿里云当前未限制，无需截断。
8. **控制台错误噪音多**：`endGroup: Error`、埋点上报失败属正常，不作为发布失败依据。
9. **登录态会间歇失效（2026-12-01 /p/23842968 实战）**：即便 `browser_data` 有历史 cookie，阿里云仍可能跳 `account.aliyun.com/login`。脚本会自动打开可见浏览器等待人工扫码/登录（默认 900s），检测到 `#title` 出现后自动继续填入发布。实测等待 108s 登录成功后全流程正常，无需重跑。若长时间未登录，检查是否有其它进程独占 profile（用 `ALIYUN_PROFILE` 指向副本）。
10. **滑块安全验证 ≠ 普通确认弹窗（2026-12-12 /p/23950792 实战，重要）**：点「发布文章」后可能弹「请完成安全验证」滑块（`.nc_scale`/`.btn_slide` 等 DOM），**必须人工拖动**。旧版脚本把它当普通「确认」连点 24 次导致发布卡住；且 `putDraft`（草稿接口）曾被误判为发布成功。v1.1 已修复：检测到滑块立即停止自动点击、保持浏览器打开等待人工（默认 300s），并把 `articleDraft/putDraft` 从成功判据中排除；另加保险——`captcha_wait=timeout` 且页面仍在 `article/new` 时强制判为 `captcha_timeout_not_published`，不再误报 published。用户未在等待窗口完成滑块则发布终止，草稿已存不丢失，人工完成滑块后可重跑。**判断阿里云是否真发布，只看 success_words 或 URL 是否跳到 `article/<id>` 详情/审核页，不要信 report.status 的 published**（草稿接口会误报）。
11. **滑块等待循环不能用 body 关键词判成功（2026-12-16 /p/23993968 实战，v1.2 重要修复）**：人工等待循环里曾用 `"审核中" in body` 判成功，但**编辑器页面本身就含"审核中"字样**，导致刚检测到滑块就误判 published 并关闭窗口，实际文章列表无此文。v1.2 修复：人工等待循环只用 `_article_detail(url)`（正则 `/article/\d+` 且不含 `/new`）判断，即**必须 URL 真正跳到文章详情页才算成功**，绝不认 body 关键词；滑块场景最终判定改为 `captcha_done and on_detail` 才 published。核查是否真发布：登录态打开 `https://developer.aliyun.com/my#/article` 看文章列表有无该标题。
12. **保活模式（用户要求"窗口停着等我回来操作"时用）**：`--login-wait <秒数>` 设很大（如 `14400`=4h），脚本检测到滑块后会一直轮询等待、窗口保持打开不关闭（`finally` 的 `ctx.close()` 只在超时/成功后执行）。检测到滑块时会在页面顶部注入红色 fixed 横幅（`z-index` 最大）提示用户拖滑块。用户完成滑块、URL 跳详情页后脚本自动写报告登记链接。注意保活期间该脚本独占 `browser_data` profile，其他平台需错峰或走副本 profile。

## 产出文件

```
outputs/aliyun/<文章ID>/
  article.md          发布用 Markdown
  source.json         标题 / 源 URL / 摘要 / 格式统计
  report.json         发布报告（title / abstract / stats / before / after / status）
  01_editor.png / 02_filled.png / 03_after_click.png / 04_final.png / 05_article.png
outputs/aliyun/aliyun_probe.json   页面 DOM 探测结果
```

## 实战记录

| 源文章 | 阿里云地址 | 结果 |
|--------|-----------|------|
| `/p/23794316` .NET Framework 4.8 Web Forms QueryString 中文乱码 | https://developer.aliyun.com/article/1790342 | v1.0，标题 101 字、正文 2531 字符、3 代码块（318 代码字符）、1 表格、3 标题、2 分割线全部保留；状态「审核中」 |
| `/p/23842968` 【Azure API 管理】导入 OpenAPI 3.1 报解析错误 | https://developer.aliyun.com/article/1792481 | v1.0，零代码块轻量文：标题 40 字、正文 2767 字符、6 标题、9 内联 code、6 链接、2 图全部保留；**登录态曾失效，等待 108s 人工重新登录后自动继续**；状态「审核中」 |
| `/p/23875507` 【Azure Service Fabric】不删除应用停止单个服务 | https://developer.aliyun.com/article/1794217 | v1.0，标题 52 字、正文 6080 字符、9 标题、35 内联 code、3 表格、2 图全部保留；等待 39s 重新登录；**大文章触发「继续发布」确认弹窗，脚本自动点掉**；状态「审核中」 |
| `/p/23909790` 【Azure Service Bus】Java SDK PeekLock SNAT 端口耗尽 | https://developer.aliyun.com/article/1795868 | v1.0，标题 65 字、正文 4030 字符、9 标题、1 代码块 460 字符、1 表格、1 图全保留；**大文章连续触发 10 次「确认」弹窗，脚本关键词覆盖自动点掉**；状态「审核中」 |
| `/p/23950792` App Service for Windows CVE-2026-142748 核验修复 | （未完成，待人工滑块） | v1.1，标题 76 字、正文 4409 字符、7 标题、1 代码块、1 表格、4 图已填；点发布弹**滑块安全验证**，脚本正确检测并停下等待 300s 但无人完成，超时终止；草稿已保存。此案例促成 v1.1 滑块检测与 putDraft 排除修复 |
| `/p/24060308` 【Azure 服务】什么是 Azure Resource Manager？ | https://developer.aliyun.com/article/1804576 | 2026-12-23，预检失效 → 等待 228s 人工登录后自动继续 → 点「发布文章」仍弹「请完成安全验证」滑块，脚本注入横幅保留可见浏览器等人工拖动，完成后检测到成功页；状态「审核中」正常 |

**2026-12-23 实战规则**：登录成功 ≠ 无人工卡点。登录等待与发布阶段滑块等待是两段独立的人工验证，脚本进入每段时都要**即时输出**「等待用户手动完成验证：请在浏览器窗口中登录/拖动滑块，完成后脚本自动继续」，不要静默轮询或等最终报告才披露；`--login-wait` 同时覆盖两段等待（自动模式由 `BLOGSYNC_LOGIN_WAIT` 下发）。
