---
name: jianshu_skill
version: 1.0.0
description: 把博客园(cnblogs)文章的标题与正文提取出来，转换成简书友好 Markdown，复用本机浏览器登录态发布到简书个人写作页（www.jianshu.com/writer）。核心解决简书「外链图转存失败」问题：先把博客园图片带 Referer 下载到本地，通过简书编辑器 file input 上传到 upload-images.jianshu.io 图床，再替换 Markdown 外链后发布。当用户要求把博客园文章发布/同步到简书、或用简书写作页发帖时使用。
author: WorkBuddy
agent_created: true
tags: [jianshu, cnblogs, markdown, publish, playwright, browser-automation, image-upload]
---

# 博客园 → 简书发布 Skill (v1.0)

把博客园公开博文的**标题 + 正文**提取出来，发布到简书个人写作页。
不需要账号密码：博客园公开抓取；简书复用工作区 `browser_data` 登录态；未登录时打开可见浏览器等待人工登录，登录后自动继续。

> **v1.0 核心（2026-12-01 /p/23842968 实战）**：简书会把 Markdown 里的外链图自动转存到自己图床，但**博客园图片有防盗链，简书服务端转存失败**，点击发布会弹「有图片未上传成功，请删除或重新上传图片」，并把正文里的图替换成 `[图片上传失败...(image-xxx)]`，导致发布被卡住。
> 解法：**本地下载 → 简书 file input 上传 → 用简书图床 URL 替换外链 → 再填正文发布**。本 skill 的 `jianshu_sync.py` v2 已完整实现并验证（2 图全部转存成功、0 失败图）。

## 一条命令

```bash
cd C:/MyHomework/Study/Sync-blog
PY="C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 正式发布（默认覆盖writer指定的笔记）
PYTHONUTF8=1 $PY tools/jianshu_sync.py "https://www.cnblogs.com/lulight/p/<文章ID>"

# 先抓取+转换+填内容+图片转存，只截图不发布（新文章建议先跑）
PYTHONUTF8=1 $PY tools/jianshu_sync.py "<URL>" --fill-only

# 新建文章发布（推荐用于每篇新文章，避免覆盖已发布笔记）
PYTHONUTF8=1 $PY tools/jianshu_sync.py "<URL>" --new

# 覆盖标题 / 指定别的写作页 / 自定义等待登录
PYTHONUTF8=1 $PY tools/jianshu_sync.py "<URL>" --title "自定义标题" --writer "<写作页URL>" --login-wait 900

# 调试：跳过图片上传（会触发简书图片失败弹窗，仅用于排查）
PYTHONUTF8=1 $PY tools/jianshu_sync.py "<URL>" --no-upload --fill-only

# DOM 探针（页面改版时先跑）
PYTHONUTF8=1 $PY tools/jianshu_probe.py --wait 10 --wait-login 900
```

环境变量：`JIANSHU_PROFILE` 可覆盖默认 `browser_data`（profile 被其它进程锁死时指向副本）。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/jianshu_sync.py` | 发布器 v2：抓取 → 图片本地下载+简书图床转存 → 填写 → 校验闸门 → 发布 → 弹窗处理 + 成功读回 |
| `tools/jianshu_clean.py` | 格式引擎：博客园 HTML → 简书 Markdown（复用 `aliyun_clean.clean()`） |
| `tools/jianshu_probe.py` | DOM 探针：dump 写作页输入框/编辑器/按钮/弹窗，支持等待人工登录 |
| `tools/fetch_cnblogs.py` | 博客园公开文章抓取（标题 + `#cnblogs_post_body` 正文） |

## 简书写作页真实 DOM（2026-12-01 实测）

默认写作页（用户指定的已有笔记）：`https://www.jianshu.com/writer#/notebooks/56827897/notes/146913758`

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题 | `input._24i7u` | 父容器 `div._3LmZO`，普通 input；用原生 setter 填入 |
| 正文 | `textarea#arthur-editor` | **Markdown 编辑器**（textarea，非 contenteditable），class `_3swFR source` |
| 发布文章（新笔记） | `a[data-action="publicize"]` | 文本「发布文章」 |
| 发布更新（已发布笔记） | `a[data-action="compile"]` | 文本「发布更新」；**此时发布会覆盖该笔记原有已发布文章** |
| 新建文章按钮 | `div._1GsW5` | 左侧「新建文章」，点后进入空白笔记（新 notes ID） |
| 图片上传入口 | `a[data-action="openImageModal"]` | 点开「插入图片」弹窗 |
| 图片 file input | `input#kalamu-upload-image` | `accept="image/gif,jpeg,jpg,png,svg"`，`multiple`，支持 `set_input_files` |
| 图片弹窗 | `div[role="dialog"]` | 标题「插入图片」，含「点击上传（可多张）」 |
| 保存状态 | `p._3-3KB` | 文本「已保存」 |
| 发布成功弹窗 | 含「发布成功，点击查看文章」+「复制链接」按钮 | 可点「复制链接」读剪贴板拿公开 URL |

登录检测：`textarea#arthur-editor` 存在即已登录；否则跳 `passport.jianshu.com` / `sign_in` 等待人工登录。

## 发布流程（v2）

1. `fetch_cnblogs` 抓标题 + 正文 HTML → `jianshu_clean.clean()` 转 Markdown（复用 aliyun_clean）。
2. 正则提取 Markdown 里的外链图 URL。
3. **图片转存**（本 skill 核心）：
   - 带 `Referer: https://www.cnblogs.com/` + `User-Agent` 下载博客园图片到本地 `outputs/jianshu/<id>/assets/`；
   - 逐张打开简书图片弹窗、`set_input_files` 上传，轮询正文直到出现新的 `upload-images.jianshu.io` URL；
   - 用简书 URL 替换 Markdown 中的原外链。
4. 原生 setter（`HTMLInputElement/HTMLTextAreaElement.prototype.value` + `input/change/blur` 事件）填标题和正文，绕过 React 受控组件。
5. **闸门**：`title` 完全匹配 + 正文长度比 ≥ 0.9 + `brokenImages == 0`（无 `[图片上传失败]`）。
6. 点 `a[data-action="publicize"]`，处理可能的发布设置弹窗（确认发布 / 图片失败确认）。
7. 轮询「发布成功」文本或文章页 URL，写 `report.json`。

## 格式引擎规则（复用 aliyun_clean）

- 代码块：`<pre><code>` → fenced Markdown，识别 `language-*` / `brush:*` / `lang-*` 语言标注。
- 表格：`<table>` → 标准 Markdown 表格，单元格 `|` 转义 `\|`。
- 标题：h1→h2、h2→h2、h3→h3（标题由标题框提供，正文从 h2 起）。
- 内联：`<code>`→反引号、`<strong>`→`**`、`<em>`→`*`、`<a>`→`[text](url)`、`<hr>`→`---`。
- 图片：`data-src`/`data-original` → `![alt](url)`，再由图片转存步骤替换为简书图床 URL。
- 字面 Markdown 特殊字符转义，避免误渲染。

## 关键坑（务必遵守）

1. **简书不接受博客园外链图**：直接粘贴外链 Markdown 会在发布时触发「有图片未上传成功」弹窗，图片变 `[图片上传失败...]`，发布卡住。**必须先转存到简书图床**（见流程第 3 步）。这是与知乎/51CTO/阿里云最大的差异——那三家会自动转存外链图。
2. **博客园图片下载要带 Referer**：直接 `requests.get(url)` 会 403，必须带 `Referer: https://www.cnblogs.com/` + `User-Agent: Mozilla/5.0`。
3. **上传图片会往正文末尾追加 Markdown**：所以填正文必须在图片上传**之后**，且填之前先 `native_set(BODY_SEL, "")` 清空，否则残留上传的图。
4. **React 受控组件**：普通 `fill()`/`value=` 不触发状态更新，必须用原生 setter + dispatch `input/change/blur`。
5. **发布弹窗要处理**：点发布后可能弹发布设置框（文集/标签/版权）或图片失败框；脚本 `handle_dialogs` 轮询 `div[role="dialog"]`，按「确认发布/确定发布/确认/确定/发布」顺序点按钮，兜底 Escape。
6. **正文是 textarea 不是富文本**：纯 HTML 粘贴路线不适用；简书 Markdown 编辑器对 fenced code / 表格支持良好。
7. **重复发布注意**：默认 writer URL 是已存在的笔记（notes/146913758），重复运行会覆盖它并可能产生多篇。发布前确认该笔记是目标。
8. **公开 URL 获取**：发布成功弹窗有「复制链接」按钮，可 `ctx.grant_permissions(["clipboard-read"], origin)` 后 `navigator.clipboard.readText()` 读取；若未捕获，可在简书文章管理页或写作页「已发布」列表查找。
9. **登录态在 `browser_data`**：与其它平台 skill 共用 profile；被锁死时用 `JIANSHU_PROFILE` 指向副本。
10. **已发布笔记的发布按钮变了（2026-12-05 /p/23875507 实战）**：默认 writer URL 指向笔记 notes/146913758，一旦它已发布过文章，工具栏的「发布文章」`a[data-action="publicize"]` 会**消失**，变成「发布更新」`a[data-action="compile"]`。此时若直接点它会把原已发布文章**覆盖**成新内容。发新文章务必加 `--new`（点 `div._1GsW5`「新建文章」创建空白笔记后再填）。脚本已兼容两种按钮：`find_publish_button()` 依次找 publicize / compile。
11. **`--fill-only` 对已发布笔记是安全的**：只改草稿、不动线上已发布版本；但若随后手动点「发布更新」就会覆盖。发现按钮是 compile 时应改用 `--new` 重跑。

## 产出文件

```
outputs/jianshu/<文章ID>/
  article.md          发布用 Markdown（已替换为简书图床 URL）
  source.json         标题 / 源 URL / 格式统计 / writer_url
  report.json         发布报告（title / stats / before / after / image_upload / status）
  assets/img1.png...  从博客园下载的原图
  01_editor.png / 02_filled.png / 03_after_publish_click.png / 04_final.png
outputs/jianshu/jianshu_probe.json   写作页 DOM 探测结果
```

## 实战记录

| 源文章 | 简书文章 | 结果 |
|--------|----------|------|
| `/p/23842968` 【Azure API 管理】导入 OpenAPI 3.1 报解析错误，怎么查呢？ | 已发布（笔记 notes/146913758；公开 URL 见 report.json / 成功弹窗「复制链接」） | v1.0，**2846 字符、2 图（全部转存简书图床、0 失败）、6 标题、9 内联 code、6 链接**；修复了外链图转存失败导致的发布卡住问题 |
| `/p/23875507` 【Azure Service Fabric】如何在不删除应用的情况下"停止"某个服务 | 新笔记 notes/147083213（`--new` 创建，未覆盖旧文章） | v2.1，6158 字符、2 图转存成功、9 标题、35 内联 code、3 表格；**发现并解决「已发布笔记发布按钮变 compile」问题，新增 `--new` + 双按钮识别** |
| `/p/23909790` 【Azure Service Bus】Java SDK PeekLock SNAT 端口耗尽 | https://www.jianshu.com/p/0043da1b189d （笔记 notes/147226931，`--new` 创建） | v2.1，4069 字符、1 图（1.17MB）转存简书图床成功 0 失败、9 标题、1 代码块、1 表格；65 字标题无需截断 |
| `/p/23950792` App Service for Windows CVE-2026-142748 核验修复 | https://www.jianshu.com/p/e726ab971ab5 （笔记 notes/147402161，`--new` 创建） | v2.1，4567 字符、4 图全部转存简书图床成功 0 失败、7 标题、1 代码块、1 表格；76 字标题无需截断 |
