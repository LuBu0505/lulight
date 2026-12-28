---
name: xingqiu_skill
version: 1.3.0
description: 把博客园(cnblogs)文章的标题、正文与图片提取出来，清洗成知识星球富文本编辑器可接受的 HTML，复用本机浏览器登录态发布到知识星球指定星球（默认「编码者卢布博客」groupId=51114241218584），并自动收录到「Azure 知识专栏」。核心解决博客园 data-src 懒加载图丢失问题：带 Referer 下载原图 → 通过编辑器图片 file chooser 上传到 article-images.zsxq.com → 替换 HTML 外链后再粘贴。未登录时自动展开扫码登录页等待人工扫码。用于用户要求把博客园文章发布/同步到知识星球、或用知识星球写作页发帖的场景。
author: WorkBuddy
agent_created: true
tags: [xingqiu, zsxq, cnblogs, publish, playwright, browser-automation, html-paste]
---

# 博客园 → 知识星球发布 Skill (v1.3)

把博客园公开博文的**标题 + 正文 + 图片**发布到知识星球文章编辑器，并自动收录到「Azure 知识专栏」。
不需要账号密码：博客园公开抓取；知识星球复用工作区 `browser_data` 登录态；未登录时自动勾选协议并展开二维码，等用户用 App 扫码后继续。

> **核心解法**：知识星球编辑器是 **Quill 富文本**，不是 Markdown textarea。用 `paste` ClipboardEvent 注入
> `text/html`，标题、列表、链接、代码块都能保留；Markdown 模式是 Tiptap，纯文本插入只会得到字面 Markdown，
> 因此默认走富文本模式。
>
> **v1.1 修复（2026-12-03 /p/13512750）**：初版文章 9 张图全部丢失，根因是博客园图片用
> `<img data-src="..." class="lazyload">`，而 `fetch_cnblogs.sanitize()` 只读 `src`，整批丢弃。
> v1.1 在清洗器中加入 `data-src`/`data-original` 回退，并实现「本地下载 → 编辑器图片按钮上传 →
> 替换外链」链路；已重新发布图片完整的正式版：
> `https://articles.zsxq.com/id_or0si7s9a4fq.html`（9 张图全部上传成功、0 占位图、已加入 Azure 知识专栏）。

## 一条命令

```bash
cd C:/MyHomework/Study/Sync-blog
PY="<带 yaml/bs4/playwright 的 Python 解释器>"

# 正式发布（默认星球：编码者卢布博客 groupId=51114241218584）
PYTHONUTF8=1 $PY tools/xingqiu_sync.py "https://www.cnblogs.com/lulight/p/<文章ID>"

# 先抓取+清洗+填写+截图，不发布（新文章建议先跑）
PYTHONUTF8=1 $PY tools/xingqiu_sync.py "<URL>" --fill-only

# 覆盖标题 / 指定别的星球写作页 / 强制重发（忽略账本）
PYTHONUTF8=1 $PY tools/xingqiu_sync.py "<URL>" --title "自定义标题" --writer "<写作页URL>" --force

# 修改已发布文章（文章须处于已发布状态；审核中无法编辑）
PYTHONUTF8=1 $PY tools/xingqiu_sync.py "<URL>" --update "https://articles.zsxq.com/id_xxx.html"

# 指定专栏（默认 Azure 知识专栏；传空字符串跳过）
PYTHONUTF8=1 $PY tools/xingqiu_sync.py "<URL>" --column "Azure 知识专栏"

# DOM 探针（页面改版时先跑；未登录时加 --wait-login 600 扫码）
PYTHONUTF8=1 $PY tools/xingqiu_probe.py --wait 8 --wait-login 600
```

也可以走统一 Harness（已接入 `config/config.yaml` 与 `blogsync/`）：

```bash
PYTHONUTF8=1 $PY -m blogsync sync "<URL>" --platforms xingqiu --mode publish --no-llm
PYTHONUTF8=1 $PY -m blogsync sync "<URL>" --platforms xingqiu --mode draft --dry-run
```

Harness 的 `draft` 模式映射为 `--fill-only`（知识星球无原生草稿接口）；报告解析兼容本脚本的 `final_url` 字段。

环境变量：`XINGQIU_PROFILE` 可覆盖默认 `browser_data`（profile 被其它进程锁死时指向副本）。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/xingqiu_sync.py` | 发布器 v1.1：抓取 → HTML 清洗 → 图片转存 → 填写 → 校验闸门 → 发布/修改 → 成功页判定 → 专栏收录 → 账本 |
| `tools/xingqiu_probe.py` | DOM 探针：dump 写作页结构，自动展开扫码登录二维码，只探测不发布 |
| `tools/fetch_cnblogs.py` | 博客园公开文章抓取（标题 + `#cnblogs_post_body` 正文 + HTML 清洗；**v1.1 起 `sanitize()` 支持 `data-src`/`data-original` 懒加载图**） |
| `tools/aliyun_clean.py` | Markdown 格式引擎（本 skill 用其 `clean()` 思路，但正文走 HTML 路线） |

## 知识星球写作页真实 DOM（2026-12-03 实测）

写作页：`https://wx.zsxq.com/article?groupId=51114241218584`
（直接打开就是编辑器，不需要先从星球首页点「写文章」；已登录时自动进入）

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题 | `input[placeholder="请在这里输入标题"]` | 普通 input，**最多 60 字**，Angular 受控组件，用原生 setter + input/change/blur 填入 |
| 正文 | `.ql-editor` | Quill 富文本 `contenteditable="true"`，**最多 100000 字** |
| 正文工具条 | `button.ql-image` 等 | Quill 工具栏；点图片按钮会弹 file chooser（`page.expect_file_chooser()` 可捕获） |
| 切换模式 | `button.editor-mode-switch` | 「切换成 Markdown 模式」，点击后弹 `div.confirm`（确定/取消） |
| 保存 | `.save.btn` | 保存草稿 |
| 发布 | `.post.btn` | 点击后跳成功页 |
| 登录页协议 | `.protocol` | 点击后勾选，再点 `.get-qr-btn` 展开二维码 |
| 登录检测 | `.ql-editor` 存在且 URL 不含 `/login` | 扫码后 URL 常先跳 `/group/init`，再回写作页 |

**成功判定（重要）**：发布成功后跳到 `https://articles.zsxq.com/id_<id>.html`。
注意域名是 **`articles.zsxq.com`**（带 s），不是 `wx.zsxq.com/article`；判成功要匹配
`articles.zsxq.com/id_`，不能用 `"/article" not in url`，否则会把成功页误判为未发布。

## 发布流程（v1.1）

1. `fetch_cnblogs` 抓标题 + 正文 HTML；`sanitize()` 清洗（h1→h2，过滤脚本/样式等，
   **`data-src`/`data-original` 回退为 `src`，这是图片不丢的关键**）。
2. `normalize_html()` 调整：
   - 代码块语言从 `<code class="language-x">` 移到 `<pre class="language-x">`（Quill 语言下拉只读 pre）；
   - 表格拆解为单元格内部段落（Quill 无 table 模块，整表粘贴会退化）；
   - `data-src`→`src` 兜底、删空段落与 `&nbsp;` 噪声。
3. 标题超过 60 字时按未闭合括号/标点边界语义截断，报告记 `title_used`。
4. **图片转存（v1.1 核心）**：带 `Referer: https://www.cnblogs.com/` 下载原图到 `assets/` →
   点 `button.ql-image` 触发 file chooser（`expect_file_chooser()` + `set_files()`）上传 →
   轮询编辑器出现新 `<img src>`（知识星球图床 `article-images.zsxq.com`）→ 用新 URL 替换 HTML 外链。
   **绝不能把博客园外链图直接粘贴**：知识星球会提示「图片粘贴不成功」并把图变成 `disableDownload` 占位图，
   还会触发内容审核。
5. 用原生 setter 填标题；`clear_editor()` 彻底清空编辑器（**v1.3 起用 `Range.selectNodeContents()`
   + `document.execCommand('delete')` 一次清掉文本与全部图片 blot**；旧版 `Ctrl+A/Backspace`
   在「修改已发布文章」模式下清不掉旧正文，会残留重复内容），再 dispatch
   `ClipboardEvent('paste', {clipboardData: DataTransfer with text/html})` 写入正文。
6. **闸门（v1.3 加固）**：标题读回完全一致 + 编辑器文本长度 ≥ 预期文本 65% + **任一图片上传失败即返回
   `STATUS: image_failed` 并停止发布（不写账本）**，彻底杜绝 `disableDownload` 占位图坏文；
   `--update` 模式额外在线核验可见 `article-images.zsxq.com` 图片数 ≥ 上传数且无 `disableDownload`。
7. 点 `.post.btn`，处理确认弹窗，轮询成功页 URL（`articles.zsxq.com/id_`），写 `report.json`。
8. **专栏收录**：默认把文章加入「Azure 知识专栏」。在星球首页 `app-topic:has(a[href="<文章URL>"]) .column`
   点「收进专栏」→ 找到 `.list-item` 中含专栏名的项（已 `selected`/「已收录」则不取消）→ 点 `.confirm.btn`。
9. 更新幂等账本 `outputs/xingqiu/published.json`（默认跳过已发布，`--force` 才重发；`--update` 可修改已发布文章）。

## 关键坑（务必遵守）

1. **不要走 Markdown 模式**：Tiptap 模式对 `keyboard.insert_text()` 只写入字面 Markdown 文本，
   `## 标题`、` ```code``` ` 不会解析。富文本 `text/html` paste 才是正确路线。
2. **标题 60 字上限**：直接 fill 超长标题会被浏览器硬截，可能留下半个括号；用 `fit_title()` 语义截断。
3. **代码块语言类放 `<pre>`**：写在 `<code>` 上 Quill 会退化为 Plain；`<pre class="language-python">` 才会选中 Python。
4. **图片必须先上传，不能贴外链**：博客园外链图在知识星球会变成 `disableDownload` 占位图并触发审核；
   同时审核中的文章不会出现在「我的文章 → 已发布」，无法用 `--update` 修复，只能重发。
5. **清空编辑器（v1.3 修复）**：`Ctrl+A/Backspace` 清不掉 Quill 图片，且在「修改文章」模式连旧正文都留着；
   必须用 `Range.selectNodeContents(el)` + `document.execCommand('delete')`，实测清空后 `textContent=0`、`img=0`，
   再逐个点残留图片 blot 按 `Delete` 兜底。
6. **懒加载图根因**：博客园是 `<img data-src="..." class="lazyload">`，`fetch_cnblogs.sanitize()` 原先只读 `src`，
   导致 9 图全丢；v1.1 已修，换页面时先确认 `outputs/xingqiu/<id>/source.json` 的 `images` 数不为 0。
7. **成功页域名是 `articles.zsxq.com`**：见上文成功判定，别用 wx 编辑器 URL 做否定判断。
8. **扫码登录**：`browser_data` profile 首次未登录会落到 `/login`；脚本自动勾选 `.protocol` 并点 `.get-qr-btn`，
   用 App 扫码即可；等待期间不要关闭浏览器窗口。
9. **重复发布**：默认有账本 `outputs/xingqiu/published.json` 防重；确需重发加 `--force`，但会在星球产生重复文章。
10. **profile 被锁**：用 `XINGQIU_PROFILE` 指向副本，或先关闭占用 `browser_data` 的浏览器进程。
11. **专栏状态判定**：`.list-item.selected` 或含「已收录」说明已在专栏，不要再次点击（会取消选中），直接点确定。
12. **大图上传别抓 base64 临时图（v1.2 修复，v1.3 去掉兜底）**：点 `button.ql-image` 上传后，Quill 会先插入
    `data:image/png;base64` 临时预览图，图床上传完成后才替换为 `article-images.zsxq.com` URL。
    v1.3 **只接受真正图床 URL**，忽略 `data:`，每张图最多 3 次尝试（失败退避 8s/16s），任一失败即
    `STATUS: image_failed` 不发布。**不要恢复 base64 兜底**：发布后平台会把 base64 变成占位图。
13. **图床 403 限流（v1.3）**：连续批量上传约 150 张后图床接口开始返回 403（页面 console 可见），
    编辑器只留 base64/外链，线上变 `disableDownload` 占位图。`xingqiu_batch.py` 已默认每 10 篇暂停 45s
    （`--pause-every` / `--pause-sec`）、`xingqiu_repair.py` 每篇间隔 10s；修复坏图用
    `PYTHONUTF8=1 $PY tools/xingqiu_repair.py`（先在线复核占位图，再逐篇 `--update` 重传）。

## 产出文件

```
outputs/xingqiu/<文章ID>/
  article.html              清洗后的发布用 HTML（图片可能已替换为知识星球图床 URL）
  source.json               原标题 / 实用标题 / 源 URL / 字数 / 图片数
  report.json               发布报告（title_used / before_publish / image_upload / column_result / status / final_url）
  01_editor.png / 02_filled.png / 03_after_publish_click.png / 04_final.png
  assets/img1.png...        从博客园下载的原图（如有）
outputs/xingqiu/published.json                 幂等账本
outputs/xingqiu/xingqiu_probe.json             写作页 DOM 探测结果
outputs/xingqiu/login_qr.png                   扫码登录二维码截图
```

## 实战记录

| 源文章 | 知识星球文章 | 结果 |
|--------|--------------|------|
| `/p/13512750` 【Azure 批处理 Azure Batch】在Azure Batch中如何通过开始任务自动安装第三方依赖的一些软件(Windows环境) | `https://articles.zsxq.com/id_or0si7s9a4fq.html` | **v1.1 正式版**：原标题 67 字语义截断为 58 字；正文 1459 字；**9 张图全部转存成功、0 占位图**；已加入「Azure 知识专栏」 |
| `/p/13512750`（旧） | `https://articles.zsxq.com/id_si070k4uab7u.html` | v1.0 失败案例：9 图因 `data-src` 被丢弃；补图时贴外链产生 `disableDownload` 占位图并进入审核中，已由上方正式版替代（账本 `_deprecated` 有记录） |
| `/p/23875507` 【Azure Service Fabric】不删除应用停止单个服务 | `https://articles.zsxq.com/id_oapb09iujd4a.html` | v1.1，标题 52 字、正文 4934 字符、2 图转存成功、**3 表格拆解为单元格段落**；已加入「Azure 知识专栏」 |
| `/p/13512360` NodeJS+Egg 发布 App Service 报 ENOENT | `https://articles.zsxq.com/id_rb9e2kkt223q.html` | 2026-12-08 批量，2 图；用 `--title` 覆盖为 44 字精简标题 |
| `/p/13512617` EF Core 访问 Sql Server 报 DbSet 错误 | `https://articles.zsxq.com/id_1ciksrdowd8o.html` | 2026-12-08 批量，0 图、正文 362 字；45 字精简标题 |
| `/p/14279338` Postman 获取 Azure AD Token 及 REST API 授权 | `https://articles.zsxq.com/id_tg9i17z0pn0a.html` | 2026-12-08 批量，**6 图（含 2 个 GIF）全部转存**；56 字精简标题 |
| `/p/23909790` 【Azure Service Bus】Java SDK PeekLock 高并发 SNAT 端口耗尽 | `https://articles.zsxq.com/id_8ehzrl4u67a1.html` | 2026-12-08，**v1.2 验证**：标题 65→59 字语义截断、正文 3320 字符、1 图（1.17MB 大图）转存 `article-images.zsxq.com` 图床、1 表格拆解；修复了 base64 临时图提前 break 的 bug；已加入「Azure 知识专栏」 |
| `/p/23950792` App Service for Windows CVE-2026-142748 核验修复 | `https://articles.zsxq.com/id_3knzwf5eer6r.html` | 2026-12-12，v1.2 稳定：标题 76→59 字语义截断、正文 3121 字符、**4 图（最大 651KB）全部转存 `article-images.zsxq.com` 图床**、1 表格拆解；已加入「Azure 知识专栏」 |
| `/p/16600123` Redisson 连接 Redis 间歇性 UnknownHostException | `https://articles.zsxq.com/id_0bf10vss6q93.html` | 2026-12-08 批量，2 图；50 字精简标题 |
| `/p/13667360` Redis 出现 SocketTimeoutException 读超时 | `https://articles.zsxq.com/id_w7txqgt47hgd.html` | 2026-12-08 批量，2 图；50 字精简标题 |

**批量发布备注（2026-12-08）**：
- `fit_title()` 对超长英文技术标题会截到半句话（如「Redis出现」）；批量迁移时用 `--title` 传 60 字内的精简标题更可读，保留原错误码/关键词即可。
- 大图上传时 `upload_images()` 偶尔读回 `data:image/png;base64,...` 临时地址（非图床 URL），**线上核验仍会落地为 `article-images.zsxq.com`**；以发布后文章页 `.content.ql-editor img` 为准，不要在填写阶段误判失败。
- 登录态可能跨天过期：批量前若脚本报 `NOT_LOGGED_IN`，需用户用 App/微信扫码一次，后续同一 profile 的连续多篇可复用。

**大批量迁移（2026-12-11）**：
- 从 `most-viewed?page=N` 抓取文章列表时，**每页篇数不固定（1~5）**，且末页远早于页码上限（本博客实际只到 180 页，204/205 为空）；先完整扫描统计真实篇数，勿按「页数×5」估算。
- 规模估算：单篇约 37~45s（基础 25s + 每图 4s），657 篇约 7.5~8.2h；建议按 50 篇/批拆批，用有序清单（aid+url）配合账本实现断点续传。
- 试点批 20 篇用默认语义截断标题、逐篇 `xingqiu_sync.py`，20/20 发布成功、64 图全转存、0 占位图；证明默认截断在批量场景可用（用户可选保留，不强制 `--title` 精简）。
- 结果记录模板：`pilot20_results.json`（逐篇 status/url）、`pilot20_verify.json`（线上抽样核验）、`pilot20_log.txt`（执行日志）。

**⚠️ 图片上传失败事故（2026-12-21，下次批量前必读）**：
- 批量发布 50 篇时，从清单 #205 起**连续 15 篇图片上传失败**：`downloaded=原图数` 但 `uploaded=0/failed=原图数`，线上文章图片为 `disableDownload` 占位图（真图 0），用户中途发现并要求停止。疑似知识星球图床上传接口在连续上传后限流/风控（前 26 篇正常，之后集中失败）。
- **当前脚本缺陷**：`upload_images()` 上传失败时用 base64 兜底，仍会被平台替换为占位图；且发布闸门只校验标题/正文长度，`failed>0` 也会照常发布 → 产生坏文。**下次修复**：`upload_images` 返回 failed 计数，任一图上传失败即中止该篇并标记 `image_failed`，不发布；去掉 base64 兜底；批次间每 10 篇暂停 60s 限速。
- **待修复文章清单**：`outputs/xingqiu/batch50_1221_STATUS.json`（15 篇坏图文章 aid/URL/标题 + 4 篇未发 #220~#223 + 修复建议），`batch50_1221_image_issues.json`（逐篇 downloaded/uploaded/failed），`batch50_1221_image_verify.json`（线上占位图实证）。
- 修复策略：15 篇坏图文章优先 `--update <已发布URL>` 重传图片；若因占位图进入「审核中」不在已发布列表，需在 App 删除后 `--force` 重发。4 篇未发文章直接续跑（账本跳过已发 46 篇）。

**修复落地（2026-12-23，v1.3）**：
- 修 `tools/xingqiu_sync.py`：`upload_images()` 返回 `(urls, errors)`，只认图床 URL、失败退避重试 3 次、
  任一失败即 `STATUS: image_failed` 不发布；`clear_editor()` 改 Range+execCommand('delete')（修 `--update` 正文重复）；
  `--update` 线上核验改为可见 `article-images.zsxq.com` 图片数与 `disableDownload` 检测。
- 新增 `tools/xingqiu_repair.py`：先在线复核占位图，跳过已恢复文章，再逐篇 `--update` 修复并限速。
- `tools/xingqiu_batch.py` 增加 `--pause-every`（默认 10）/`--pause-sec`（默认 45）限速。
- 实测 #205 `/p/17694406` 用 `--update` 修复成功：线上 3 张真图、0 占位图、正文不再重复（此前 `clear_editor` 缺陷已修）。
- 2026-12-23 成果：15/15 坏图文章修复并线上复核（`outputs/xingqiu/repair_verify_1223.json`）；新发布 18 篇（#220~#236、#238），0 图片异常。
- **每日发文上限（2026-12-23 用户反馈）**：当天 15 次修改 + 18 篇新文后触及知识星球每日发文上限，用户要求暂停。
  后续每日新文建议控制在 **15~20 篇以内**，并在批处理中使用 `--pause-every 10 --pause-sec 45`；
  达上限时先停，次日再续跑（暂停状态记录模板 `outputs/xingqiu/PAUSE_1223_STATUS.json`）。
- **Agent 自动模式大图上传超时（2026-12-23 晚）**：`/p/24060308` 单图 733,268 字节下载成功，
  但上传轮询 3 次均 timeout（8s/16s 退避，无 4xx 响应），`STATUS: image_failed`，Agent 两轮尝试均未发布。
  v1.3 `image_failed` 主动阻断坏图的机制按预期生效；属明确失败 `failed`，入 `pending.json` 下一轮重试即可，
  连续超时先压缩图片再单平台补发；此时同样要即时输出「图片上传超时，需重试/压缩图片」而非等最终报告。

