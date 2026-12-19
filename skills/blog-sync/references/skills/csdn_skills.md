---
name: csdn_skills
version: 1.0.0
description: 把博客园(cnblogs)文章的标题、正文、图片、代码块、表格一次同步到 CSDN 个人博客（mp.csdn.net/mp_blog/creation/editor）。复用本机浏览器登录态，未登录时打开可见浏览器等待人工扫码登录，登录后自动填写并发布；粘贴 HTML 时 CSDN 会自动把外链图转存到 i-blog.csdnimg.cn，博客园防盗链不再是问题。当用户要求把博客园文章发布/同步到 CSDN 时使用。
author: WorkBuddy
agent_created: true
tags: [csdn, mp.csdn.net, cnblogs, ckeditor, publish, playwright, browser-automation]
---

# 博客园 → CSDN 发布 Skill (v1.0)

**项目路径**: `C:\MyHomework\Study\Sync-blog`

不需要账号密码：博客园公开抓取；CSDN 复用工作区 `browser_data` 的登录态。未登录时脚本会打开可见浏览器停在 `passport.csdn.net/login`，提示用户手动登录，登录成功后自动继续填入并发布。

## 一条命令

```bash
cd C:/MyHomework/Study/Sync-blog
PY="C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 正式发布（默认）
PYTHONUTF8=1 $PY tools/csdn_sync.py "https://www.cnblogs.com/lulight/p/<文章ID>"

# 只抓取+填写+截图，不保存不发布（新文章/改版后先跑这个）
PYTHONUTF8=1 $PY tools/csdn_sync.py "<URL>" --fill-only

# 存为草稿
PYTHONUTF8=1 $PY tools/csdn_sync.py "<URL>" --draft

# 覆盖标题 / 追加标签 / 自定义摘要
PYTHONUTF8=1 $PY tools/csdn_sync.py "<URL>" --title "自定义标题" --tags "SNAT,PeekLock" --summary "自定义摘要"

# 页面改版时先探测 DOM（--switch-md 会顺带点一次「使用 MD 编辑器」看反应）
PYTHONUTF8=1 $PY tools/csdn_probe.py --login-wait 900
```

`CSDN_PROFILE` 环境变量可覆盖默认 `browser_data`（profile 被其它进程锁死时指向副本）。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/csdn_sync.py` | 主发布器：抓取 → 清洗 → 登录等待 → 填标题 → 粘贴正文 → 等图片转存 → 填摘要 → 补标签 → 校验闸门 → 发布/草稿 → 回读文章地址 |
| `tools/csdn_clean.py` | 格式引擎：博客园 HTML → CKEditor 可接受语义 HTML（标题层级、pre 纯文本、表格、img/a 属性白名单） |
| `tools/csdn_probe.py` | DOM 探针：dump 输入框/容器/按钮/iframe，支持等待人工登录、`--switch-md` |
| `tools/fetch_cnblogs.py` | 博客园公开文章抓取（标题 + `#cnblogs_post_body` 正文，支持 lazyload `data-src`） |

## 写作页真实 DOM（2026-12-08 实测）

写作页：`https://mp.csdn.net/mp_blog/creation/editor`

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题 | `textarea#txtTitle` | **是 textarea 不是 input**，`maxlength="100"`，页面提示「还需输入 N 个字」，最少 5 字 |
| 正文 | `iframe.cke_wysiwyg_frame` 内 `body` | CKEditor 4 富文本；**外层文档没有 contenteditable**，`EDITABLE:0` 是正常的 |
| CKEditor 实例 | `window.CKEDITOR.instances.editor` | 存在，但**不要**用 `setData('')` 清空（会破坏 editable） |
| 摘要 | `textarea[placeholder^="摘要"]` | 256 字上限；另有隐藏的旧版 `#txtSammary` |
| 文章标签 | `button.tag__btn-tag.active`「添加文章标签」 | 必填项；CSDN 按正文自动推荐 3 个，已选标签是 `.el_mcm-tag.is-closable` |
| 标签输入 | `input[placeholder*="Enter键入可添加自定义标签"]` | 点按钮后弹「标签」弹窗才可见 |
| 发布 | `button`「发布博客」 | class `btn-outline-danger ml16` |
| 存草稿 | `button`「保存草稿」 | class `btn-outline-secondary` |
| 成功页 | `https://mp.csdn.net/mp_blog/creation/success/<id>` | 文案「发布成功！正在审核中」 |
| 公开地址 | `https://blog.csdn.net/<用户名>/article/details/<id>` | 成功页「查看文章」链接即此地址 |

登录检测：cookie 里有 `UserName` / `UserToken` 即已登录；未登录会落到 `passport.csdn.net/login`。

## 发布流程

1. `fetch_cnblogs.fetch()` + `extract_title()` + `extract_body()` → `sanitize()` 取干净 HTML。
2. `csdn_clean.clean()` 收敛成编辑器 HTML，并统计 h2/h3、代码块、表格、图片、链接。
3. Playwright 持久化上下文打开写作页；未登录则轮询等待人工登录（默认 900 秒）。
4. 等 `iframe.cke_wysiwyg_frame` 就绪 → 填标题（`fill()` + 读回校验）。
5. 正文：在 iframe 内用选区 `execCommand('delete')` 清空 → **光标 collapse 回 body** → 派发 `ClipboardEvent('paste')` 带 `text/html`。
6. 轮询最多 75 秒，等所有 `<img>` 的 src 变成 `i-blog.csdnimg.cn`（CSDN 自动转存）。
7. 填摘要（正文纯文本前 217 字，按句号/逗号断句）。
8. `--tags` 有值时打开标签弹窗逐个添加；默认沿用 CSDN 自动推荐的 3 个。
9. 校验闸门：标题一致、正文 textLen / 原文纯文本 ≥ 0.8、h2≥1、pre/table/img 数量达标；不通过则中止不发布。
10. 点「发布博客」→ 轮询 60 秒处理可能出现的确认按钮/协议勾选 → 判定成功 → 从成功页取公开地址 → 写 `report.json` 与 `outputs/csdn/published.json` 幂等账本。

## 格式引擎规则

- 标题：h1→h2、h2→h2、h3→h3、h5/h6→h4（文章标题由 `#txtTitle` 提供，正文从 h2 起）
- 代码块：`<pre>` 内只保留纯文本（剔除博客园的行号插件与高亮 span），保留换行
- 表格：`<td>/<th>` 去掉内部 `<p>` 包裹，保留 `class="cke_show_border"` 让 CKEditor 显示边框
- 图片：`src` 取 `data-src` / `data-original` 回退（博客园 lazyload），alt 补全；粘贴时 CSDN 自动转存
- 链接：保留 `href`，`javascript:`/`#` 链接 unwrap 成纯文本
- 其余标签只保留白名单（p/h2-h4/ul/ol/li/blockquote/strong/em/code/pre/a/hr/img/table/tr/td/th/br/del/sup/sub），属性全部剥离防脏样式

## 关键坑（务必遵守）

1. **正文在 iframe 里**：`page.locator('body')` / `#editor .ace_text-input` 这套旧选择器全部失效；正确做法是 `iframe.cke_wysiwyg_frame` 的 `contentDocument.body`。
2. **清空编辑器的两个禁忌**：`body.innerHTML = ''` 和 `CKEDITOR.instances.editor.setData('')` 都会把编辑器搞残，之后 paste 进去内容为 0 字。正确写法是选区 `selectNodeContents(body)` + `execCommand('delete')`。
3. **清空后必须复位光标**：`execCommand('delete')` 之后 selection 为空，直接 dispatch paste 会被 CKEditor 丢弃（表现：`共 0 字`）。必须 `range.setStart(body, 0); range.collapse(true); sel.addRange(range)` 再粘贴。
4. **图片靠 paste 自动转存**：CSDN 在粘贴时调 `bizapi.csdn.net/resource-api/v1/image/external/storage` 把外链图搬到 `i-blog.csdnimg.cn`，所以博客园防盗链不影响；但转存是异步的，要轮询 img src 而不是粘贴完立刻校验。直接 `setData(外链图)` 不会触发转存。
5. **标题框是 textarea**：`#txtTitle`，100 字上限、最少 5 字；用 `fill()` 后要用 `input_value()` 读回校验。
6. **标签必填，但不用手填**：CSDN 会按正文自动推荐 3 个（本次是 azure/java/microsoft）。`--tags` 是追加：单词型标签（`SNAT`）实测可加入，含空格的（`Azure Service Bus`）在候选匹配里会失败。
7. **摘要不填也能发**：平台自动截取正文前 256 字；脚本仍主动填（217 字），文案更可控。
8. **成功页不是文章页**：发布后落在 `mp.csdn.net/mp_blog/creation/success/<id>`，公开地址要从页面里「查看文章」的 `blog.csdn.net/.../article/details/<id>` 链接取。
9. **「使用 MD 编辑器」点了没反应**：`a.cke_button__switchmarkdown` 点击后编辑器仍是 CKEditor（`TEXTAREA:4`、无新编辑器实例），不要依赖切换 MD 模式。
10. **页面里有 AI 助手 iframe**（`app-blog.csdn.net/csdn/aiChatNew`），找控件时要限定在主 frame 或编辑器 frame，避免误点。
11. **代码块无语法高亮**：富文本里 `<pre>` 是原生 pre，CSDN 不会自动转成带高亮的代码卡片（已知限制，文本完整性不受影响）。
12. **登录态会失效**：`browser_data` 里 cookie 过期就会落到 passport 登录页；脚本自动等人工登录（默认 900s），检测到 `UserName` cookie 后自动继续，无需重跑。

## 产出文件

```
outputs/csdn/<文章ID>/
  article.html        粘贴进编辑器的 HTML
  source.json         标题 / 源 URL / 摘要 / 格式统计
  report.json         发布报告（title / summary / stats / checks / after / status / article_url）
  01_editor.png 02_filled.png 03_after_click.png
outputs/csdn/published.json      幂等账本（博客园 URL → CSDN 地址）
outputs/csdn/csdn_probe.json     页面 DOM 探测结果
```

## 实战记录

| 源文章 | CSDN 地址 | 结果 |
|--------|-----------|------|
| `/p/23909790` 【Azure Service Bus】Java SDK PeekLock SNAT 端口耗尽 | https://blog.csdn.net/lubu123456/article/details/172061499 | v1.0，标题 65 字、正文 2933 字、9 标题（h2×6/h3×3）、1 代码块 460 字符、1 表格 7 行、1 图、4 链接全部保留；图片自动转存 `i-blog.csdnimg.cn/img_convert/8075754c...png`（1809×779 正常加载）；标签 azure/java/microsoft + SNAT；状态「发布成功！正在审核中」 |
| `/p/23950792` App Service for Windows CVE-2026-142748 核验修复 | https://mp.csdn.net/mp_blog/creation/success/172309623 | 2026-12-12，标题 76 字、正文 3118 字、7 标题（h2×5/h3×2）、1 代码块、1 表格、**4 图全部转存 CSDN 图床**、6 链接全保留；标签 azure/windows/.net 自动选中；状态「发布成功！审核中」 |
