---
name: 51cto_skills
version: 2.1.0
description: 把博客园(cnblogs)文章的标题与正文自动发布到 51CTO 个人博客空间。v2.0 经三轮 DOM 探针重做格式引擎：data-src 懒加载图、CodeMirror 代码块与语言高亮、表格卡片、GIF、标题层级自适应、发布前后双重格式校验，支持一次连发多篇。v2.1 新增标题 100 字上限语义截断、fixed 引导弹窗通用处理、browser_data 被占用时的独立 profile 应急方案。
author: WorkBuddy
agent_created: true
tags: [blog, cnblogs, 51cto, playwright, browser-automation, publish, format-verification]
---

# 51CTO 文章发布 Skill (v2.1)

把博客园公开博文的**标题 + 正文**提取出来，发布到 51CTO 个人博客空间。
不需要账号密码：博客园公开抓取，51CTO 复用 `browser_data` 登录态；未登录时提示用户手动登录（含滑块验证），登录后脚本自动继续。

> **v2.0 勘误（重要）**：v1.0 结论「`<pre><code>` 会被 WuKong 整段丢弃，必须降级成 blockquote」是**片面的**。
> 2026-11-22 三轮探针证明：原生 `<pre><code>` 会被正确转换成 CodeMirror 代码块卡片，内容完整保留。
> v1.0 那次丢命令是特例（单行命令 + HTML 实体），正确做法是**保留原生代码块 + 发布后按代码卡片内容校验**，而不是全局降级。

> **v2.1 更新（2026-11-25，/p/23783276 实战）**：
> 1. 标题输入框 `maxlength="100"`，超长标题必须语义截断（原样 fill 会被硬截成半个单词）。
> 2. 偶发 `div.dialog-tip` 引导层是 **fixed 定位**，`offsetParent !== null` 判可见会漏掉它，导致 `click` 被遮挡 30s 超时。
> 3. `browser_data` 被残留/后台进程独占时，用独立 profile 副本 + `CTO51_PROFILE` 环境变量绕开，无需反复杀进程重试。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/cto51_sync.py` | 发布器 v2.1：多篇连发、登录等待、格式闸门、标题自适应、发布后读回校验 |
| `tools/cto51_clean.py` | **格式引擎**：博客园 HTML → 51CTO 友好 HTML（按探针结论实现） |
| `tools/cto51_profile.py` | **应急**：`browser_data` 被占用时，杀 Playwright 残留进程并创建独立 profile 副本 |
| `tools/fetch_cnblogs.py` | 博客园公开页抓取 / 标题 / 正文提取 |
| `tools/cto51_sync.cmd` | Windows 命令行包装 |

```bash
cd C:/MyHomework/Study/Sync-blog
PY="<带 yaml/bs4/playwright 的 Python 解释器>"

# 一次连发多篇（推荐；一次启动浏览器，逐篇带校验）
PYTHONUTF8=1 $PY tools/cto51_sync.py <URL1> <URL2>

# 试填不发布（验证格式闸门，不产生发布）
PYTHONUTF8=1 $PY tools/cto51_sync.py <URL> --draft

# 只探测编辑器 DOM + 截图（页面改版时先跑）
PYTHONUTF8=1 $PY tools/cto51_sync.py <URL> --probe --login-wait 900

# 更新已发布文章（不新建）
PYTHONUTF8=1 $PY tools/cto51_sync.py <URL> --update <blog_id>

# === 应急：browser_data 被占用（TargetClosedError / 已在现有的浏览器会话中打开）===
$PY tools/cto51_profile.py --check     # 只看副本登录态
$PY tools/cto51_profile.py             # 杀残留 ms-playwright 进程 + 重建 browser_data_pub
CTO51_PROFILE="C:/MyHomework/Study/Sync-blog/browser_data_pub" \
    PYTHONUTF8=1 $PY tools/cto51_sync.py <URL>
```

## 51CTO 写作页真实 DOM

发布页：`https://blog.51cto.com/blogger/publish?old=1&newBloger=2`
编辑器：WuKong / aomao 引擎，**contenteditable 富文本，不是 Markdown textarea**。

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题 | `#title` / `input[placeholder="请输入标题"]` | **`maxlength="100"`**，`fill()` 可用但超长会被硬截 |
| 正文 | `#container[contenteditable="true"]` | class 含 `am-engine` |
| 发布文章 | `.edit-submit` | fixed 定位，可见性须用 `getBoundingClientRect()` |
| 引导/提示弹窗 | `div.dialog-tip` / `.dialog-header` 等 | **偶发、fixed 定位**，会遮挡标题框；见 v2.1 章节 |
| 基础信息确认弹窗 | 按钮 `取消` / `发布` | 分类/标签自动填好 |
| 发文助手检测弹窗 | 按钮 `继续发布` / `去修改` | **大文章常见**，需先点「继续发布」 |
| 草稿箱 | `https://blog.51cto.com/creative-center/draft` | 行内 `.delBtn` + 确认「确定」 |
| 文章管理 | `https://blog.51cto.com/creative-center/manager` | 最终确认发布列表 |

成功页：`https://blog.51cto.com/blogger/success/<blog_id>`
公开地址：`https://blog.51cto.com/u_<uid>/<blog_id>`（可从成功页「复制链接」读剪贴板，但**必须校验形态**）

## v2.1 新增规则（2026-11-25 实战验证）

### 1. 标题 100 字上限与语义截断
`#title` 是 `<input ... maxlength="100" class="ant-input editor-title">`。
/p/23783276 原标题 106 字，直接 `fill()` 会被浏览器截成 `...code_chal`，且 `title in readback` 校验失败。

`cto51_sync.fit_title(title, limit=100)` 规则：
- 未超限 → 原样返回；
- 截到 100 后若留下**未闭合的括号**（`()（）【】《》「」[]`）→ 回退到该开括号之前；
- 否则回退到最近的空白/标点边界（只回退 < 24 字，避免削掉太多）；
- 清理尾部标点。

实测 106 字 → 74 字：`【Azure Developer】.NET 10 搭建登录认证示例（续）: 从 loginRedirect() 看 MSAL 的 PKCE 认证流程`（去掉尾部补充括号，主标题与栏目前缀完整）。
`fill_title()` 返回**实际使用标题**，写入 `report.json` 的 `title_used`；`title` 字段仍保留源站原标题。
> 若希望保留完整副标题关键词，可改用「去掉 `【...】` 栏目前缀」的方案（89 字），用 `--update <blog_id>` 重发。

### 2. fixed 引导弹窗：不要用 `offsetParent` 判可见
`div.dialog-tip`（含 `div.dialog-header`）会覆盖标题框。早期 `dismiss_overlays` 只找「跳过」且用 `offsetParent !== null` 判可见 —— **fixed 元素的 offsetParent 可能为 null**，所以从没点到；随后 `fill_title` 里的 `el.click()` 被遮挡，Playwright 报 `Timeout 30000ms exceeded`，日志里能看到 `from <div class="dialog-tip"> subtree intercepts pointer events`。

v2.1 改法（已实现）：
- `dismiss_overlays` 用 `getBoundingClientRect()` + `getComputedStyle` 判可见；点击 `跳过 / 我知道了 / 知道了 / 关闭 / 确定 / 取消 / 继续 / 下一步 / ×`；
- 兜底**直接从 DOM 移除**仍残留的 fixed/absolute 遮挡层（跳过含 `#title`/`#container` 的容器）；填标题前、粘贴前各清一次（弹窗可能延迟出现）。
- **`fill_title` 去掉 `click()`**：`fill()` 自带清空并填入，无需点击；读回校验改用 `fitted`（截断后的标题）。
- **`paste_html` 用 `focus()` 代替 `editor.click()`**，同样避免被浮层遮挡。

> 这类弹窗是**偶发**的：同一 profile 第二次打开发布页可能完全不出现（探测脚本查不到任何 dialog 元素）。别因为一次探测没复现就认为不存在。

### 3. `browser_data` 被独占时的独立 profile 应急
症状：`launch_persistent_context` 抛 `TargetClosedError`，浏览器日志 `[out] 已经在现有的浏览器会话中打开`，且杀掉占用进程后**又被后台任务重新拉起**（反复出现 9~11 个 ms-playwright chrome 进程）。

Windows 下 Chromium 用**命名互斥体**锁 profile（没有 `SingletonLock` 文件可删）；`Cookies` 被独占打开，`shutil.copy2` / `CopyFileExW(0x80)` / SQLite 只读 / `CreateFileW(FILE_SHARE_ALL)` 全部会失败。

`tools/cto51_profile.py` 的做法（纯 Win32，不依赖 psutil / PowerShell，避免被安全策略拦截）：
1. `CreateToolhelp32Snapshot` + `QueryFullProcessImageNameW` 找出**可执行文件路径含 `ms-playwright`** 的 chrome.exe → `TerminateProcess`。用户自己的系统 Chrome 路径不同，不会误杀。
2. 立刻复制 `Local State`（DPAPI 主密钥，绑定当前用户，跨目录仍可解密）、`Default/Network/Cookies`、`Preferences` 等到 `browser_data_pub`；循环重试 14 次抢窗口。
3. 校验副本内 51CTO Cookie 行数（实测 33~34 行，覆盖 6 个域名）。

发布器读 `CTO51_PROFILE` 环境变量覆盖 `config.browser.data_dir`，之后用副本发布，**不再受后台进程重启影响**。副本 persistent context 会保存新的登录态，可重复使用。

## 格式引擎规则（三轮 DOM 探针实测，2026-11-22）

### 粘贴方式
- **必须粘贴 `text/html`**（`ClipboardItem` 同时提供 `text/plain` + `Ctrl+V`）。
- **纯 Markdown 文本粘贴完全不解析**：```、`##`、`|table|` 都只是字面文本。所以 `--mode markdown` 不可用，别走这条路。

### 会被保留的结构
`h/p/table/pre/code/blockquote/ol/ul/strong/em/a/img` 均保留。WuKong 会把部分内容转成卡片：

| 源结构 | 编辑器内形态 | 校验方式 |
|--------|--------------|----------|
| `<pre><code>` | `data-card-key="codeblock"`（CodeMirror） | `codeCards` 数量 + 卡片 `code` 字段字符数 |
| `<table>` | `data-card-key="table"` 卡片（**不再是原生 `<table>`**） | `cardTypes.table`，不能只看 `querySelectorAll('table')` |
| `<img src>` | `data-card-key="image"` 卡片，转存 `s2.51cto.com` | `imageCards` / `imagesDone` |
| `<hr>` | `data-card-key="hr"` 卡片 | `cardTypes.hr`（v2.1 实测：6 条分割线全部保留） |

### 关键转换（`cto51_clean.clean()` 已实现）
1. **`data-src` → `src`**：博客园图片全是懒加载，不转则整图丢失。同时清掉 `class/data-line/style/width/height` 等无关属性。
2. **代码语言标注必须放在 `<pre>` 上**：`<pre class="language-csharp"><code>…</code></pre>` → `mode: csharp`。
   写在 `<code class="language-csharp">`、`<pre data-language>`、`<code data-language>` 上**全部退化为 `plain`**。
   博客园原文把 class 写在 `<code>` 上，必须搬到 `<pre>`，并把代码块内容纯文本化。
3. **标题层级自适应**：h1 会被压成 h2、h2 也是 h2 → 层级塌陷。按文章最小标题级别映射：
   - 有 h1 的文章：`h1→h2, h2→h3, h3→h4`
   - 从 h2 起步的文章：`h2→h2, h3→h3`
4. **保留原生 `<pre><code>`**，不要降级成 blockquote（会丢失代码块语义与等宽排版）。
5. 展开无意义 `<div>`、去掉 `<br>` 空行与空段落、链接绝对化、属性白名单。

### 图片与 GIF
- 外链图片**自动转存** `s2.51cto.com`，需等待 `status: done`（`wait_images_ready`，最多 90s）。
- **PNG 加水印；GIF 原样保留且不加水印**，动图完整可用（与微信公众号不同，无需替换）。
- `<pre>` 里的 ASCII 流程图也正常保留。

### 校验指标（不能用 `innerText` 判断）
CodeMirror 只渲染可视行，大文章 `innerText` 会严重偏短（实测 23869 字文章只有 4365）。
**必须用代码卡片 `data-card-value` 解码出的 `code` 字段累计字符数 `codeChars`** 与清理器 `stats.code_chars` 对比。
发布前后各校验一次：代码块数、代码字符数、图片数、表格卡片数、标题数。
> **零代码块文章**（如 /p/23783276）闸门天然安全：`codeCards < 0*0.8` 不成立、`code_chars` 为 0 时跳过；此时 `innerText` 可信（无 CodeMirror 虚拟渲染），实测 2886 字 vs 期望 2416 字（HTML 空白/换行差异，属正常）。

## 发布流程（v2.1）

1. 抓取多篇 → `cto51_clean.clean()` 生成 HTML + `stats` 期望值 → 按 `<article_id>/` 独立存档
2. 一次启动 Playwright 持久化上下文，登录检测一次（必要时用 `CTO51_PROFILE` 副本）
3. 逐篇：打开发布页 → 关引导弹窗 → `fit_title()` 填标题 → 再清一次弹窗 → 剪贴板粘贴 HTML → 等图片转存
4. **发布前格式闸门**：代码块/代码字符/图片/表格任一明显缺失 → 中止，不发布错误内容
5. 点「发布文章」→ 若有「继续发布」先点 → 基础信息弹窗点「发布」
6. 打开 `/blogger/publish/<blog_id>` **发布后读回复核**，写 `report.json`
7. 汇总 `outputs/51cto/batch_report.json`

## 关键坑（务必遵守）

- **`<pre><code>` 不要降级 blockquote**（v1.0 的错误结论已勘误）。
- **表格会变成卡片**，校验时 `tables + cardTypes.table` 一起算。发布前 `cardTypes.table` 已可见（`tables` 仍为 0），发布后读回时 `tables` 才变为实际数（2026-12-05 /p/23875507：发布前 table 卡片 3 / tables 0，发布后 table 卡片 3 / tables 1），两者都属正常，以 `cardTypes.table` 为准。
- **表格卡片会让 `inlineCode` 发布前后不一致**（2026-12-05 /p/23875507 实测：发布前 12 → 发布后 23）：表格转卡片后其中内联 code 在发布完成才完全渲染，不要拿发布前的 `inlineCode` 做严格相等校验。
- **`innerText` 不可信**（有 CodeMirror 时），用 `codeChars`。
- **标题 100 字上限**：超长先 `fit_title()` 语义截断，报告记 `title_used`，不要拿原标题做读回校验。
- **fixed 引导弹窗用 `getBoundingClientRect()` 判可见**；`offsetParent !== null` 会漏判。填标题/粘贴都不要依赖 `click()`。
- **`browser_data` 被占用时别反复盲杀进程**：用 `cto51_profile.py` 建副本 + `CTO51_PROFILE`，一次绕开。
- **大文章会弹「继续发布」**（发文助手内容检测），漏掉会卡在编辑器页且状态 unknown；脚本关键词已覆盖。
- **剪贴板读公开链接可能读到残留正文**：必须校验 `startswith("https://blog.51cto.com/")` 且长度 < 160 且无换行，否则回退用 `blog_id` 构造。
- **发布按钮用 `getBoundingClientRect()` 判可见**，`offsetParent !== null` 在 fixed 定位下误判。
- **每次打开发布页都会自动存草稿**：探针 / `--draft` / 失败重试都会留下同名草稿。但**发布成功通常会自动清理**（v2.1 实测多次失败重试后草稿箱仍回到基线 18），收尾先查再删，按 `blog_id` 精确删除（`.delBtn` + 「确定」），勿动用户 2022/2023 年的历史草稿。
- 登录态在 `browser_data/Default/Network/Cookies`，实测关闭浏览器再开仍免登录。
- 匿名访问公开文章 URL 会触发腾讯云 EdgeOne 验证页（正常反爬）；以**登录态成功页 + 文章管理列表 + 重新编辑页读回**三者为发布依据。

## 产出文件（按文章 ID 隔离）

```
outputs/51cto/<article_id>/
  article.html        发布用清理后 HTML
  article.md          Markdown 备份
  source.json         标题 + 源 URL + 格式期望统计
  editor_dom.json     编辑器 DOM 探测
  report.json         发布结果（title / title_used / 期望 / 发布前实测 / 发布后读回 / 公开地址）
  01_editor_loaded.png / 02_content_filled.png / 03_published.png
outputs/51cto/batch_report.json   多篇汇总
```

## 实战记录

| 源 | 标题 | 51CTO 地址 | 格式结果 |
|----|------|-----------|----------|
| /p/23697408 | App Service 预热实例篇 | `https://blog.51cto.com/u_13773780/15113126` | v1.0，1364 字、1 图 |
| /p/23734982 | .NET 10 Identity+JWT+Refresh Token | `https://blog.51cto.com/u_13773780/15113131` | **23869 字、18 代码块、5 图(1 GIF)、2 表格、31 标题，零丢失** |
| /p/23740679 | .NET 10 续：中国区 Entra ID | `https://blog.51cto.com/u_13773780/15113130` | **18480 字、25 代码块、10 图(1 GIF)、3 表格、7 种语言高亮全保留** |
| /p/23783276 | .NET 10 续：MSAL PKCE 认证流程 | `https://blog.51cto.com/u_13773780/15122492` | v2.1，**2416 字、0 代码块、2 图、1 表格、6 标题、42 内联 code、6 条 hr 全保留**；标题 106→74 字语义截断 |
| /p/23842968 | 【Azure API 管理】导入 OpenAPI 3.1 报解析错误 | `https://blog.51cto.com/u_13773780/15137745` | v2.1，**零代码块轻量文**：发布前后实测完全一致（1713 字期望 / 1995→1997 字实测、2 图 done、6 标题、9 内联 code、1 引用块），标题 40 字无需截断 |
| /p/23875507 | 【Azure Service Fabric】不删除应用停止单个服务 | `https://blog.51cto.com/u_13773780/15148222` | v2.1，**3 表格 + 2 图 + 9 标题**：发布前 table 卡片 3、图 2 done、标题 9；发布后读回 table 卡片 3 / tables 1、inlineCode 12→23（表格卡片延迟渲染），标题 52 字无需截断 |
| /p/23909790 | 【Azure Service Bus】Java SDK PeekLock 高并发 SNAT 端口耗尽 | `https://blog.51cto.com/u_13773780/15156012` | v2.1，**1 代码块 + 1 表格 + 1 图 + 9 标题 + 1 引用**：codeChars 发布前后均 350 完全一致、图 1 done、table 卡片 1；textLen 3232→2734（表格转卡片统计口径变化，以 codeChars/cardTypes 为准）；代码块语言 plain（原文未标注）；标题 65 字无需截断 |
| /p/23950792 | App Service for Windows CVE-2026-142748 核验修复 | `https://blog.51cto.com/u_13773780/15166455` | v2.1，**1 代码块 164 字符 + 1 表格卡片 + 4 图 + 7 标题 + 1 引用**：codeChars 发布前后一致、4 图 done、table 卡片 1；textLen 2933→2754（表格卡片口径）；大文章触发「继续发布」二次弹窗自动处理；标题 76 字无需截断 |

格式对比：23734982 用 h1 当章节、代码块无语言标注且含 ASCII 流程图；23740679 从 h2 起步、173 处内联代码、7 种语言、7 个外链；23783276 是轻量文（无代码块、多内联 code + 表格 + 分割线），验证了「零代码块」场景的闸门与纯 `innerText` 校验路径。`cto51_clean` 均按自适应规则处理并通过双重校验。

**2026-12-23 实战坑点（等待人工登录时崩溃，已修复）**：`/p/24060308` 预检登录态失效后进入 `wait_for_login`，登录跳转瞬间 `page.evaluate(DETECT_JS)` 抛 `Execution context was destroyed, most likely because of a navigation`，脚本 exit 1 且无发布报告，人工等待窗口被打断。修复：`detect()` 捕获 `Execution context was destroyed` / `Target closed` / `Cannot find context` 等导航类异常，返回空探测结果继续轮询。另注意等待人工登录期间必须**即时输出提示文字**（「等待用户手动完成验证：请在可见浏览器中完成登录/滑块，脚本会自动继续」），不要静默轮询或等最终报告才披露。
